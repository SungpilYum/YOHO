from threading import Event

import numpy as np
import pytest

from yoho.domain import Segment
from yoho.moss_job import merge_window, transcribe_moss
from yoho.moss_memory import estimate_window, overlap_length, plan_windows
from yoho.resume import can_continue


def test_limit_uses_available_memory_and_large_windows():
    assert estimate_window(8 * 1024**3, 2, 'maximum') > estimate_window(8 * 1024**3, 2, 'stable')
    assert estimate_window(8 * 1024**3, 4, 'stable') < estimate_window(8 * 1024**3, 2, 'stable')
    cuda = estimate_window(round(7.18 * 1024**3), 2, 'stable', 'cuda')
    assert 300 < cuda < 900 and len(plan_windows(900, cuda)) > 1
    assert plan_windows(45, 600) == [[0, 45]]
    windows = plan_windows(144, 65)
    assert len(windows) == 3 and windows[0][0] == 0 and windows[-1][1] == 144
    assert all(end - start + overlap_length(end - start) <= 65 for start, end in windows)


def test_recording_beyond_the_model_context_is_planned_to_the_end():
    duration = 3 * 60 * 60
    windows = plan_windows(duration, 24 * 60 * 60)
    assert len(windows) == 3 and windows[0][0] == 0 and windows[-1][1] == duration
    assert all(end - start + overlap_length(end - start) < 90 * 60 for start, end in windows)


def test_apple_memory_reserve_allows_short_audio_with_low_headroom():
    for device in ('mlx', 'mps'):
        window = estimate_window(768 * 1024**2, 2, 'stable', device)
        assert plan_windows(17, window) == [[0, 17]]


def test_overlap_reconciles_swapped_ids_and_preserves_unmatched_distinctions():
    previous = [Segment(15, 18, '이 부분부터 이어서 말씀할게요', 'A'),
                Segment(19, 21, '지금 말씀하신 내용을 이해했습니다', 'B')]
    mapped = merge_window([Segment(15, 18, previous[0].text, 'S02'),
                           Segment(19, 21, previous[1].text, 'S01'),
                           Segment(23, 24, '계속하는 대사입니다', 'S02'),
                           Segment(25, 26, '다른 쪽 다음 발화', 'S01')], previous, 22, 'recording', 1)
    assert [row.speaker for row in mapped] == ['A', 'B']
    unmatched = [Segment(24, 25, '새 목소리입니다', 'S01'), Segment(25, 26, '그다음 화자입니다', 'S02')]
    assert [row.speaker for row in merge_window(unmatched, previous, 22, 'recording', 1)] == ['확인 · 2A', '확인 · 2B']


def test_fixed_speakers_use_timing_and_keep_the_requested_limit():
    previous = [Segment(14, 16, '첫 사람 발화입니다', 'A'),
                Segment(17, 20, '둘째가 말씀했어요', 'B')]
    current = [Segment(14.1, 15.9, '문장이 다르게 인식됐어요', 'S02'),
               Segment(17.1, 19.9, '다른 표현입니다', 'S01'),
               Segment(22, 23, '첫 사람의 이어지는 말', 'S02'),
               Segment(24, 25, '둘째의 이어지는 말', 'S01'),
               Segment(26, 27, '모델이 추가한 번호', 'S03')]
    rows = merge_window(current, previous, 20, 'recording', 2, count=2)
    assert [row.speaker for row in rows] == ['A', 'B', '미지정']
    assert [row.speaker for row in merge_window(current[2:], [], 20, 'recording', count=2)] == ['A', 'B', '미지정']
    assert [row.speaker for row in merge_window(current[2:], previous, 20, 'recording', 2, count=2)] == ['미지정'] * 3


@pytest.fixture
def job_fixture(tmp_path, monkeypatch):
    from yoho import moss, moss_job, runtime

    audio = tmp_path / 'conversation.wav'
    audio.write_bytes(b'fixture')
    samples = np.full(64 * 16000, .04, dtype=np.float32)
    monkeypatch.setattr(runtime, 'load_audio', lambda _: samples)
    monkeypatch.setattr(runtime, 'device_spec', lambda: ('cpu', None))
    monkeypatch.setattr(moss, 'prepare_model', lambda *_: (None, None, None))
    monkeypatch.setattr(moss_job, 'available_bytes', lambda _: 10**10)
    monkeypatch.setattr(moss_job, 'estimate_window', lambda *_: 90)
    monkeypatch.setattr(moss_job, 'release_scratch', lambda *_: None)
    monkeypatch.setattr('yoho.speaker_audit.model_path', lambda: tmp_path)
    return audio


def test_expected_two_keeps_eight_labels_and_hard_limit_does_not(job_fixture, monkeypatch):
    raw = ''.join(f'[{i*8}][S{i+1:02}]한국어 대화 음성입니다[{(i+1)*8}]' for i in range(8))
    prompts = []

    def decode(_model, _tok, _processor, _samples, prompt, *_):
        prompts.append(prompt)
        return raw

    monkeypatch.setattr('yoho.moss_job.decode_torch', decode)
    common = (job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(), lambda _: None,
              None, lambda *_: None, lambda *_: None, 'moss', 'stable')
    hinted = transcribe_moss(*common, speaker_policy='hint')
    fixed = transcribe_moss(*common, speaker_policy='fixed')
    assert 'This is an estimate' in prompts[0] and 'There are exactly' in prompts[1]
    assert hinted.detected_speakers == 8 and hinted.speaker_mode == 'hint'
    assert fixed.detected_speakers == 2 and fixed.speaker_mode == 'fixed'
    assert hinted.resume_data['signature']['speaker_policy'] == 'hint'
    assert 'speaker_policy' not in fixed.resume_data['signature']


def test_oom_resplits_with_only_moss_and_committable_windows(job_fixture, monkeypatch):
    from yoho import moss_job

    lengths = []
    snapshots = []
    replanned = {}

    def capture(doc):
        data = doc.resume_data
        snapshots.append((list(data['completed']), can_continue(data)))
        count = len(data['windows'])
        if count > 1 and not data['completed']:
            replanned.setdefault(count, bool(data.get('draft_ids')))

    def decode(_model, _tokenizer, _processor, samples, _prompt, _cancel, _limit, draft, *_):
        seconds = len(samples) / 16000
        lengths.append(seconds)
        if len(lengths) == 1:
            draft('[0][S01]여기까지 먼저 저장한 말입니다[5]')
        if len(lengths) <= 2:
            raise MemoryError('test allocation')
        raw = f'[0][S01]여기까지 첫 사람의 말입니다[5][5][S02]이어지는 대화입니다[{seconds}]'
        draft(raw)
        return raw

    monkeypatch.setattr(moss_job, 'decode_torch', decode)
    doc = transcribe_moss(job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(),
                         capture, None, lambda *_: None, lambda *_: None, 'moss', 'stable')
    assert lengths == [64, 32, 16, 20, 40]
    assert replanned == {2: True, 3: True}
    assert doc.resume_data['complete'] and doc.resume_data['completed'] == [0, 1, 2]
    assert ([0], True) in snapshots and len({part.id for part in doc.segments}) == len(doc.segments)
    assert doc.diarization_model == 'MOSS'
    assert set(doc.resume_data['speaker_audit']['windows']) == {'0', '1', '2'}


def test_single_moss_pass_keeps_suspicious_text_and_skips_speaker_audit(job_fixture, monkeypatch):
    from yoho import moss_job
    from yoho.review_warnings import visible_warning

    calls = []

    def decode(*_):
        calls.append(True)
        return '[0][S01]This sounds like an English translation.[4]'

    monkeypatch.setattr(moss_job, 'decode_torch', decode)
    doc = transcribe_moss(job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(),
                          lambda _: None, None, lambda *_: None, lambda *_: None, 'moss', 'stable')
    assert len(calls) == 1 and doc.resume_data['completed'] == [0] and doc.resume_data['complete']
    assert 'speaker_audit' not in doc.resume_data and doc.segments[0].speaker == 'A'
    warning = visible_warning(doc.segments[0], 3)
    assert '영어' in warning and '끝부분' in warning


def test_empty_moss_output_is_reported_without_a_second_pass(job_fixture, monkeypatch):
    calls = []

    def decode(*_):
        calls.append(True)
        return ''

    monkeypatch.setattr('yoho.moss_job.decode_torch', decode)
    doc = transcribe_moss(job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(),
                          lambda _: None, None, lambda *_: None, lambda *_: None, 'moss', 'stable')
    assert len(calls) == 1 and not doc.segments and doc.resume_data['empty_windows'] == [0]


def test_completed_checkpoint_beats_farther_draft_and_keeps_user_corrections(tmp_path):
    from yoho.domain import Transcript
    from yoho.resume import recover_progress
    from yoho.revisions import edit
    from yoho.workspace import AudioIdentity, encode_document

    audio_hash = 'a' * 64
    signature = {'format': 2, 'engine': 'moss', 'audio_sha256': audio_hash}
    old = Segment(0, 6, '처음 생성된 대사', 'A', id='shared')
    edit(old, 'speaker', 'B')
    edit(old, 'text', '사용자 교정')
    draft = Segment(12, 20, '다시 나올 대사', 'B', id='unmatched')
    edit(draft, 'text', '초안에 남긴 사용자 교정')
    saved = Transcript('audio.wav', [old, draft], resume_data={
        'signature': signature, 'windows': [[0, 30]], 'completed': [], 'until': 20,
        'draft_ids': ['shared', 'unmatched']})
    checkpoint = Transcript('audio.wav', [Segment(0, 6, '다시 생성된 대사', 'A', id='shared')],
        resume_data={'signature': signature, 'windows': [[0, 10], [10, 30]], 'completed': [0], 'until': 10})
    path = tmp_path / 'work.yoho'
    path.with_suffix('.yoho.progress.json').write_text(encode_document(checkpoint), encoding='utf-8')

    restored = recover_progress(saved, path, AudioIdentity(audio_hash, 0, 0, 0))
    assert can_continue(restored.resume_data) and restored.resume_data['until'] == 10
    assert restored.segments[0].text == '사용자 교정' and restored.segments[0].speaker == 'B'
    assert restored.segments[1].text == '초안에 남긴 사용자 교정' and restored.segments[1].revision_unmatched
