from threading import Event

import numpy as np
import pytest

from yoho.domain import Segment, Transcript
from yoho.moss_job import merge_solo_window, merge_window, transcribe_moss
from yoho.moss_memory import estimate_window, overlap_length, plan_windows
from yoho.resume import can_continue
from yoho.transcription_recovery import WindowOutputError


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


def test_moss_only_resumes_with_a_full_minute_of_context_and_no_embedding(job_fixture, monkeypatch):
    from copy import deepcopy
    from yoho import runtime
    from yoho.engine import Cancelled, transcribe
    from yoho.moss_presets import MOSS_ONLY
    from yoho.revisions import edit

    cancel = Event()
    audio = np.full(240 * 16000, .04, dtype=np.float32)
    monkeypatch.setattr(runtime, 'load_audio', lambda _: audio)
    monkeypatch.setattr('yoho.moss_job.estimate_window', lambda *_: 196)
    monkeypatch.setattr('yoho.speaker_audit.SpeakerAudit', lambda *_a, **_k: pytest.fail('ER started'))
    calls, snapshots = [], []
    draft_text = ('[0][S02]첫 화자 샘플[4][4.45][S01]둘째 화자 샘플[8.45]'
                  '[18.9][S02]첫 화자 대화가 길게 이어집니다[24.9][51.9][S01]다른 화자가 이어서 이야기합니다[58.9]')

    def decode(_model, _tok, _processor, samples, _prompt, _cancel, _limit, draft, *_):
        assert '禁止省略时间戳' in _prompt
        calls.append(len(samples) / 16000)
        if len(calls) == 1:
            return '[70][S01]첫 화자 대화가 길게 이어집니다[76][103][S02]다른 화자가 이어서 이야기합니다[110]'
        draft(draft_text)
        return (draft_text + '[72.9][S02]첫 사람이 다시 말합니다[80.9]'
                '[85.9][S01]둘째 사람도 계속 말합니다[91.9]')

    monkeypatch.setattr('yoho.moss_job.decode_torch', decode)

    def interrupt(doc):
        snapshots.append(deepcopy(doc))
        if doc.resume_data['completed'] == [0]:
            cancel.set()

    with pytest.raises(Cancelled):
        transcribe(job_fixture, key=MOSS_ONLY, num_speakers=2, cancel=cancel, partial=interrupt)
    saved = snapshots[-1]
    saved_rows = [row.id for row in saved.segments]
    edit(saved.segments[-1], 'text', '사용자가 수정한 대화')
    assert can_continue(saved.resume_data)

    result = transcribe(job_fixture, key=MOSS_ONLY, num_speakers=2, resume=saved,
                        partial=lambda doc: snapshots.append(deepcopy(doc)))
    assert calls == [120, 188.9]
    assert any(doc.resume_data.get('moss_window_progress') == {'index': 1, 'percent': 27} for doc in snapshots)
    assert result.resume_data['completed'] == [0, 1] and 'speaker_audit' not in result.resume_data
    speech = [row for row in result.segments if row.speaker]
    assert [row.speaker for row in speech] == ['A', 'B', 'A', 'B']
    assert len(result.segments) - len(speech) == 3
    assert [row.id for row in speech[:2]] == saved_rows
    assert speech[1].versions['text']['user'] == '사용자가 수정한 대화'


def test_moss_only_requests_timestamps_on_the_first_long_pass(job_fixture, monkeypatch):
    from yoho.engine import transcribe
    from yoho.moss_presets import MOSS_ONLY

    monkeypatch.setattr('yoho.runtime.load_audio', lambda _: np.full(360 * 16000, .04, dtype=np.float32))
    monkeypatch.setattr('yoho.moss_job.estimate_window', lambda *_: 400)
    prompts = []

    def decode(_model, _tok, _processor, samples, prompt, *_):
        prompts.append(prompt)
        if '禁止省略时间戳' not in prompt:
            return '[S01]시간표시가 없는 대화'
        return f'[0][S01]시간표시가 있는 대화[{len(samples) / 16000}]'

    monkeypatch.setattr('yoho.moss_job.decode_torch', decode)
    result = transcribe(job_fixture, key=MOSS_ONLY, num_speakers=2)
    assert len(prompts) == 1 and '禁止省略时间戳' in prompts[0]
    assert result.resume_data['windows'] == [[0, 360]] and result.resume_data['completed'] == [0]
    assert result.resume_data.get('window_revision', 0) == 0 and result.resume_data['complete']
    assert result.segments[-1].end == 360


@pytest.mark.parametrize('body,expected', [('S01', 'B'), ('S02', 'A'), ('S03', '미지정')])
def test_solo_hints_keep_absent_speakers_out_of_the_body(body, expected):
    # Only A is present in the overlap. Both established speakers were sampled.
    existing = [Segment(0, 5, '앞에서 말한 사람', 'B'), Segment(55, 60, '긴 대답입니다', 'A')]
    parts = [Segment(55, 60, existing[1].text, 'S02'), Segment(65, 68, '새 대답', body)]
    _, added = merge_solo_window(parts, existing, 60, 50, 80, 'test', None, {},
                                 hints={'S01': 'B', 'S02': 'A'})
    assert [(r.speaker, r.text) for r in added] == [(expected, '새 대답')]


def test_contradictory_speaker_samples_go_to_final_review():
    existing = [Segment(0, 5, '앞에서 말한 사람', 'B'), Segment(55, 60, '긴 대답입니다', 'A')]
    parts = [Segment(55, 60, existing[1].text, 'S02'), Segment(65, 68, '새 대답', 'S01')]
    _, added = merge_solo_window(parts, existing, 60, 50, 80, 'test', None, {},
                                 hints={'S01': 'A', 'S02': 'B'})
    assert added[0].speaker == '미지정'


def test_hints_sample_each_confirmed_speaker_and_reject_ambiguous_ids():
    from yoho.moss_final_speakers import prefix_mapping, window_prefix
    rows = [Segment(i*6, i*6+4, label, label) for i, label in enumerate(('B', 'A', 'C', '확인 · 1/A', 'D'))]
    audio = np.arange(30*16000, dtype=np.float32)
    clip, spans = window_prefix(audio, rows, 24)
    assert list(spans) == ['A', 'B', 'C']
    assert clip[0] == audio[6*16000]
    assert len(clip) == round(13.35*16000)
    decoded = [Segment(a, b, '예시', raw) for (a,b), raw in zip(spans.values(), ('S02','S01','S03'))]
    assert prefix_mapping(decoded, spans) == {'S02':'A', 'S01':'B', 'S03':'C'}
    decoded[2].speaker = 'S01'
    assert not prefix_mapping(decoded, spans)
    # Even a speaker who has only said a short "yes" is included every time.
    _, short = window_prefix(audio, [Segment(0, 4, '질문', 'A'), Segment(5, 5.4, '네', 'B')], 6)
    assert set(short) == {'A', 'B'}
    utterances = [Segment(a, b, '말', raw) for (a,b), raw in zip(short.values(), ('S01','S02'))]
    assert not prefix_mapping(utterances, short)


def test_moss_retries_native_audio_when_a_hint_bleeds_into_dialogue(monkeypatch):
    from yoho.moss_job import transcribe_windows
    monkeypatch.setattr('yoho.moss_recovery.uncovered_speech', lambda *_: iter(()))
    rows = [Segment(2, 6, '첫 사람', 'A'), Segment(12, 16, '둘째 사람', 'B')]
    windows = [[0, 20], [20, 40]]
    doc = Transcript('recording', rows, resume_data={'signature': {'audio_sha256': 'test'},
                     'duration': 40, 'completed': [0], 'windows': windows})
    lengths = []
    def decode(audio, *_):
        lengths.append(len(audio) / 16000)
        if len(lengths) == 1:
            return '[0][S01]샘플[4][4.5][S02]샘플과 실제 대사가 이어짐[11]'
        return '[2][S02]첫 사람[6][12][S01]둘째 사람[16][22][S01]원래 대화[26]'
    result = transcribe_windows(doc, np.ones(40*16000, np.float32), windows, decode, None,
                                'ko', 2, None, 'hint', '', 'cpu', lambda _: None, lambda _: None,
                                Event(), lambda _: None, bridge_capacity=60)
    assert lengths == [48.9, 40.]
    assert [(r.start,r.end,r.text,r.speaker) for r in result.segments if r.speaker] == [
        (2,6,'첫 사람','A'), (12,16,'둘째 사람','B'), (22,26,'원래 대화','B')]


def test_moss_only_does_not_duplicate_a_turn_split_into_two_rows():
    first = Segment(64, 69, '첫 문장입니다 이어지는 두 번째 문장입니다', 'A')
    second = Segment(72, 75, '두 번째 화자의 발화입니다', 'B')
    parts = [Segment(64, 66, '첫 문장입니다', 'S02'),
             Segment(66.2, 69, '이어지는 두 번째 문장입니다', 'S02'),
             Segment(72, 75, second.text, 'S01'),
             Segment(82, 86, '앞에서 말하던 사람이 계속합니다', 'S02')]
    _, added = merge_solo_window(parts, [first, second], 80, 20, 140, 'recording', 2, {})
    assert [(row.text, row.speaker) for row in added] == [(parts[-1].text, 'A')]


def test_moss_only_keeps_manual_removals_when_resumed_overlap_repeats_them():
    anchor = Segment(45, 50, '계속 이어지는 대화입니다', 'A')
    parts = [Segment(36, 40, '삭제했던 대사입니다', 'S01'),
             Segment(45, 50, anchor.text, 'S01'),
             Segment(62, 65, '새로운 대사입니다', 'S01')]
    _, added = merge_solo_window(parts, [anchor], 60, 5, 115, 'recording', 1, {}, [(35, 42)])
    assert [(row.start, row.speaker) for row in added] == [(62, 'A')]


def test_moss_recovery_backtracks_60_seconds_and_prevents_a_chain_of_unassigned_speakers(monkeypatch):
    from yoho.moss_recovery import repair_window

    samples = np.arange(360 * 16000, dtype=np.float32) / 16000
    monkeypatch.setattr('faster_whisper.vad.get_speech_timestamps',
                        lambda audio, *_: [{'start': 0, 'end': len(audio)}])
    doc = Transcript('sample.wav', [Segment(60, 90, '첫 화자의 겹치는 기준 대사', 'A'),
                                    Segment(90, 120, '둘째 화자의 겹치는 기준 대사', 'B')])
    partial_rows = [Segment(60, 90, doc.segments[0].text, 'S01'),
                    Segment(90, 120, doc.segments[1].text, 'S02'),
                    Segment(120, 155, '첫 화자의 정상적으로 전사된 대사', 'S01')]
    calls = []

    def decode(audio):
        calls.append((round(float(audio[0])), len(audio) / 16000))
        if len(calls) == 1:
            return ('[0][S02]둘째 화자의 겹치는 기준 대사[25]'
                    '[25][S01]첫 화자의 정상적으로 전사된 대사[60]'
                    '[60][S02]빠졌던 둘째 화자의 대사입니다[98]')
        return ('[0][S01]첫 화자의 정상적으로 전사된 대사[22]'
                '[22][S02]빠졌던 둘째 화자의 대사입니다[60]'
                '[60][S01]빠졌던 첫 화자의 대사입니다[107]')

    _, rows = repair_window(doc, samples, partial_rows, 120, 60, 240, 'recording', 2,
                            decode, Event(), lambda _: None, 'cuda')
    assert calls == [(95, 145), (133, 107)]
    assert [(row.start, row.speaker) for row in rows] == [(120, 'A'), (155, 'B'), (193, 'A')]
    assert doc.resume_data['moss_speaker_trace'][rows[1].id]['raw'] == 'S02'
    assert doc.resume_data['moss_speaker_trace'][rows[1].id]['linked'] == 'B'
    assert doc.resume_data['moss_window_log'][0]['retries'][0]['reason'] == 'missing_dialogue'
    assert not doc.resume_data.get('moss_unresolved_gaps')

    doc.segments.extend(rows)
    following = [Segment(180, 193, rows[1].text, 'S01'), Segment(193, 240, rows[2].text, 'S02'),
                 Segment(240, 300, '다음 구간의 둘째 화자', 'S01'),
                 Segment(300, 360, '다음 구간의 첫 화자', 'S02')]
    _, rows = repair_window(doc, samples, following, 240, 180, 360, 'recording', 2,
                            lambda _: pytest.fail('anchored window should not need recovery'),
                            Event(), lambda _: None, 'cuda')
    assert [(row.start, row.speaker) for row in rows] == [(240, 'B'), (300, 'A')]


def test_unlinked_window_preserves_dialogue_and_defers_speaker_recovery(monkeypatch):
    from yoho.moss_recovery import repair_window
    monkeypatch.setattr('faster_whisper.vad.get_speech_timestamps', lambda *_: [])
    doc = Transcript('sample.wav', [Segment(0, 30, '앞 대사', 'A'), Segment(30, 60, '다음 대사', 'B')])
    primary = [Segment(60, 80, '첫 번째 대사', 'S01'), Segment(80, 100, '두 번째 대사', 'S02'),
               Segment(100, 120, '세 번째 대사', 'S01')]
    _, rows = repair_window(doc, np.zeros(120*16000, np.float32), primary, 60, 0, 120, 'recording', None,
                            lambda _: pytest.fail('speaker replay during ASR'), Event(), lambda _: None, 'cuda')
    assert [row.text for row in rows] == [row.text for row in primary]
    assert all(row.speaker.startswith('확인 · ') for row in rows)
    assert doc.resume_data['moss_window_log'][0]['retries'] == []


def test_moss_retries_the_same_gap_when_the_first_replay_only_transcribes_context(monkeypatch):
    from yoho.moss_recovery import repair_window

    monkeypatch.setattr('faster_whisper.vad.get_speech_timestamps',
                        lambda audio, *_: [{'start': 0, 'end': len(audio)}])
    samples = np.arange(240 * 16000, dtype=np.float32) / 16000
    doc = Transcript('sample.wav', [Segment(62, 120, '지금까지 저장된 대화입니다', 'A')])
    calls = []

    def decode(audio):
        calls.append((round(float(audio[0])), len(audio) / 16000))
        if len(calls) == 1:
            return '[2][S02]지금까지 저장된 대화입니다[60]'
        return '[0][S01]지금까지 저장된 대화입니다[48][48][S01]복구된 대화입니다[168]'

    _, rows = repair_window(doc, samples, [], 120, 60, 240, 'recording', None,
                            decode, Event(), lambda _: None, 'cuda')
    assert calls == [(60, 180), (72, 168)]
    assert [(row.start, row.end, row.speaker) for row in rows] == [(120, 240, 'A')]
    assert not doc.resume_data.get('moss_unresolved_gaps')


def test_moss_resume_repairs_a_legacy_checkpoint_tail_before_decoding_the_next_window(monkeypatch):
    from yoho.moss_job import transcribe_windows
    from yoho.review_warnings import TAIL

    monkeypatch.setattr('faster_whisper.vad.get_speech_timestamps',
                        lambda audio, *_: [{'start': 0, 'end': len(audio)}])
    samples = np.arange(180 * 16000, dtype=np.float32) / 16000
    saved = Segment(0, 60, '앞에 저장된 첫 화자의 대화', 'A', review_warnings={'text': TAIL})
    doc = Transcript('sample.wav', [saved], resume_data={'signature': {'audio_sha256': 'recording'},
                     'completed': [0], 'until': 120, 'duration': 180})
    calls = []

    def decode(audio, *_):
        calls.append(round(float(audio[0])))
        if len(calls) == 1:
            return '[0][S02]앞에 저장된 첫 화자의 대화[60][60][S02]예전 작업에서 빠진 대사입니다[120]'
        return '[0][S01]예전 작업에서 빠진 대사입니다[60][60][S01]다음 구간의 대사입니다[120]'

    result = transcribe_windows(doc, samples, [[0, 120], [120, 180]], decode, None,
                                'ko', None, None, None, '', 'cuda',
                                lambda _: None, lambda _: None, Event(), lambda _: None)
    assert calls == [0, 60]
    assert [(row.start, row.speaker) for row in result.segments] == [(0, 'A'), (60, 'A'), (120, 'A')]
    assert result.segments[0].id == saved.id and 'text' not in result.segments[0].review_warnings


def test_moss_final_batch_verifies_each_line_and_preserves_manual_edits():
    from yoho.moss_job import transcribe_windows
    from yoho.review_warnings import mark_speaker
    from yoho.revisions import edit

    first, second = '확인 · 431.9/A', '확인 · 431.9/B'
    rows = [Segment(506, 510, '기존 첫 번째 화자 기준입니다', 'A'),
            Segment(522, 526, '기존 첫 번째 화자가 다시 말합니다', 'A'),
            Segment(550, 554, '기존 둘째 화자의 기준 대화입니다', 'B'),
            Segment(580, 584, '기존 둘째 화자의 이어지는 대화입니다', 'B'),
            Segment(609, 613, '첫 번째 확인 그룹의 대화입니다', first),
            Segment(618, 622, '첫 번째 그룹에서 이어갑니다', first),
            Segment(742, 746, '두 번째 확인 그룹의 대화입니다', second),
            Segment(750, 754, '두 번째 그룹에서 이어갑니다', second),
            Segment(950, 954, '이전 구간에서 이어받은 화자입니다', second),
            Segment(1200, 1204, '나중까지 이어진 발화입니다', second)]
    for row in rows:
        mark_speaker(row, row.speaker)
    edited = rows[-1]
    edit(edited, 'speaker', '직접 붙인 화자')
    edit(edited, 'text', '직접 작성한 대사')
    timestamp_snapshot = [(r.id, r.start, r.end, r.text) for r in rows]
    trace = {row.id: {'raw': 'S02', 'linked': second} for row in rows[6:]}
    doc = Transcript('sample.wav', rows, resume_data={'signature': {'audio_sha256': 'test'}, 'duration': 1300,
                     'completed': [0, 1, 2], 'moss_speaker_trace': trace})
    windows = [[0, 431.859], [431.859, 863.718], [863.718, 1300]]
    samples = np.broadcast_to(np.array(1, dtype=np.float32), (1300 * 16000,))
    calls = []

    def decode(audio, *_):
        calls.append(len(audio) / 16000)
        # Two 4-second anchor clips, five eligible targets and two closing anchors.
        return ''.join(f'[{.45+4.45*i:.2f}][{raw}]기준 발화[{4.45+4.45*i:.2f}]'
                       for i, raw in enumerate(('S02','S01','S02','S02','S02','S02','S02','S01','S02')))

    def run():
        return transcribe_windows(doc, samples, windows, decode, None, 'ko', 2, None, 'hint', '', 'cuda',
                                  lambda _: None, lambda _: None, Event(), lambda _: None, bridge_capacity=450)

    output = run()
    assert calls == [40.05]
    assert len(output.resume_data['moss_final_speakers']['done']) == 5
    original_rows = [r for r in output.segments if r.speaker]
    assert [r.speaker for r in original_rows] == ['A', 'A', 'B', 'B', 'A', 'A', 'A', 'A', 'A', '직접 붙인 화자']
    assert [(r.id, r.start, r.end, r.text) for r in original_rows] == timestamp_snapshot
    assert trace[original_rows[-2].id]['linked'] == 'A'
    run()
    assert calls == [40.05]


def test_final_speaker_batches_resume_without_rechecking_saved_audio(monkeypatch):
    from yoho import moss_final_speakers as final
    from yoho.engine import Cancelled

    rows = [Segment(i * 5, i * 5 + 4, '기준 대화', speaker)
            for i, speaker in enumerate(('A', 'B', 'A', 'B'))]
    targets = [Segment(22 + 5*i, 26 + 5*i, '검토할 대화', '미지정') for i in range(4)]
    doc = Transcript('sample.wav', rows + targets)
    samples = np.zeros(45 * 16000, dtype=np.float32)
    calls = []

    def classify(_samples, _anchors, group, _decode):
        calls.append([r.id for r in group])
        if len(calls) == 1:
            raise MemoryError()
        return {r.id: 'B' for r in group}

    monkeypatch.setattr(final, 'classify', classify)
    monkeypatch.setattr(final, 'release_scratch', lambda _: None)
    cancel = Event()
    def stop_after_first_batch(checkpoint):
        if checkpoint.resume_data['moss_final_speakers']['done']:
            cancel.set()

    with pytest.raises(Cancelled):
        final.recover_final(doc, samples, 180, None, cancel, lambda _: None, stop_after_first_batch, 'cuda')
    assert [r.speaker for r in targets] == ['B', 'B', '미지정', '미지정']
    saved = Transcript.from_data(doc.to_data())
    final.recover_final(saved, samples, 180, None, Event(), lambda _: None, lambda _: None, 'cuda')
    assert calls == [[r.id for r in targets], [r.id for r in targets[:2]], [r.id for r in targets[2:]]]
    assert saved.resume_data['moss_final_speakers']['done'] == [r.id for r in targets]


def test_moss_wide_bridge_keeps_a_group_when_the_replay_merges_confirmed_speakers():
    from dataclasses import replace
    from yoho.moss_speaker_recovery import compare_speakers

    group = '확인 · 60.0/A'
    reference = [Segment(i * 6, i * 6 + 5, f'이 문장은 번호 {i}의 비교 대사입니다', label)
                 for i, label in enumerate(('A', 'A', 'B', 'B', group, group))]
    aliases, matches = compare_speakers([replace(row, speaker='S01') for row in reference], reference, [group])
    assert not aliases
    assert all(matches[label]['S01']['rows'] == 2 for label in ('A', 'B', group))


def test_full_speaker_preset_reuses_timeline_and_connects_swapped_labels(job_fixture, monkeypatch):
    from concurrent.futures import Future
    from copy import deepcopy
    from yoho.diarization import Turn
    from yoho.engine import Cancelled, transcribe
    from yoho.moss_presets import MOSS_FULL_SPEAKERS

    cancel = Event()
    submissions, decodes, saves = [], [], []
    monkeypatch.setattr('faster_whisper.vad.get_speech_timestamps', lambda *_: [])
    monkeypatch.setattr('yoho.speaker_audit.SpeakerAudit', lambda *_a, **_k: pytest.fail('representative-only audit started'))

    class FinishedTask(Future):
        @property
        def future(self):
            return self

    def submit(session, samples, count):
        submissions.append((len(samples) // 16000, count, session.provider))
        task = FinishedTask()
        task.set_result([Turn(1, 4, 'A'), Turn(6, 9, 'B'), Turn(26, 29, 'A'), Turn(31, 34, 'B'), Turn(51, 54, 'B')])
        return task

    def decode(_model, _tokenizer, _processor, samples, *_):
        decodes.append(len(samples) // 16000)
        if len(decodes) == 1:
            return '[1][S01]처음에 말하는 화자[4][6][S02]두 번째 화자 대화[9]'
        return '[1][S02]처음 화자가 다시 말합니다[4][6][S01]두 번째 화자도 다시 말합니다[9]'

    def interrupt(doc):
        saves.append(deepcopy(doc))
        if doc.resume_data['completed'] == [0]:
            cancel.set()

    monkeypatch.setattr('yoho.speaker_process.SpeakerSession.submit', submit)
    monkeypatch.setattr('yoho.moss_job.decode_torch', decode)
    with pytest.raises(Cancelled):
        transcribe(job_fixture, key=MOSS_FULL_SPEAKERS, num_speakers=2, cancel=cancel, partial=interrupt)
    saved = saves[-1]
    assert saved.resume_data['full_speaker_turns'] and can_continue(saved.resume_data)
    assert 'speaker_audit' not in saved.resume_data
    result = transcribe(job_fixture, key=MOSS_FULL_SPEAKERS, num_speakers=2, resume=saved)
    assert submissions == [(64, 2, 'cpu')]
    assert decodes == [25, 25, 14]
    assert [row.speaker for row in result.segments[:4]] == ['A', 'B', 'A', 'B']
    assert [row.id for row in result.segments[:2]] == [row.id for row in saved.segments]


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
    assert lengths == [64, 54, 45, 23.75]
    assert replanned == {2: True}
    assert doc.resume_data['moss_input_limit'] == 45
    assert doc.resume_data['complete'] and doc.resume_data['completed'] == [0, 1]
    assert ([0], True) in snapshots and len({part.id for part in doc.segments}) == len(doc.segments)
    assert doc.diarization_model == 'MOSS'
    assert set(doc.resume_data['speaker_audit']['windows']) == {'0', '1'}


def test_legacy_stable_checkpoint_replans_only_unsaved_audio(job_fixture, monkeypatch):
    from yoho.engine import transcribe
    from yoho.moss_presets import MOSS_ONLY
    from yoho.resume import signature
    from yoho.revisions import edit

    monkeypatch.setattr('yoho.runtime.load_audio', lambda _: np.ones(240 * 16000, dtype=np.float32))
    estimates, lengths = [], []

    def estimate(_free, _cache, policy, _device):
        estimates.append(policy)
        return 180

    def decode(_model, _tok, _processor, samples, *_):
        duration = len(samples) / 16000
        lengths.append(duration)
        return f'[0][S01]이어서 전사한 대화[{duration}]'

    monkeypatch.setattr('yoho.moss_job.estimate_window', estimate)
    monkeypatch.setattr('yoho.moss_job.decode_torch', decode)
    monkeypatch.setattr('faster_whisper.vad.get_speech_timestamps', lambda *_: [])
    monkeypatch.setattr('yoho.moss_speaker_recovery.recover_speakers', lambda *_: False)
    spec = signature(job_fixture, MOSS_ONLY, 'ko', None, '', memory_policy='stable')
    row = Segment(20, 30, '저장된 원래 대화', 'A')
    edit(row, 'text', '저장된 수정본')
    edit(row, 'speaker', 'B')
    checkpoint = Transcript(str(job_fixture), [row], resume_data={
        'signature': spec, 'windows': [[start, start + 40] for start in range(0, 240, 40)],
        'completed': [0, 1], 'until': 80,
    })
    result = transcribe(job_fixture, key=MOSS_ONLY, language='ko', resume=checkpoint)

    assert estimates == ['maximum']
    assert lengths == [140, 140]
    assert result.resume_data['windows'] == [[0, 40], [40, 80], [80, 160], [160, 240]]
    assert result.resume_data['completed'] == [0, 1, 2, 3]
    assert result.resume_data['signature'] == spec
    restored = next(segment for segment in result.segments if segment.id == row.id)
    assert restored.versions['text']['user'] == '저장된 수정본'
    assert restored.versions['speaker']['user'] == 'B'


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


def test_missing_timestamps_retry_preserves_whole_recording(job_fixture, monkeypatch):
    calls = []

    def decode(_model, _tok, _processor, _samples, prompt, *_):
        calls.append(prompt)
        return '[S01]한국어 대사' if len(calls) == 1 else '[0][S01]한국어 대사[63]'

    monkeypatch.setattr('yoho.moss_job.decode_torch', decode)
    doc = transcribe_moss(job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(),
                          lambda _: None, None, lambda *_: None, lambda *_: None, 'moss', 'stable')
    assert len(calls) == 2 and '禁止省略时间戳' in calls[-1]
    assert [row.text for row in doc.segments] == ['한국어 대사']
    assert doc.resume_data['completed'] == [0] and 'speaker_audit' not in doc.resume_data


def test_missing_timestamps_in_long_window_retries_only_smaller_pieces(job_fixture, monkeypatch):
    from yoho import moss_job, runtime

    monkeypatch.setattr(runtime, 'load_audio', lambda _: np.full(360*16000, .04, dtype=np.float32))
    monkeypatch.setattr(moss_job, 'estimate_window', lambda *_: 500)
    lengths = []

    def decode(_model, _tok, _processor, samples, prompt, *_):
        seconds = len(samples)/16000
        lengths.append(seconds)
        if seconds > 120:
            return '[S01]시간표시 없는 대사'
        assert '禁止省略时间戳' in prompt
        return f'[0][S01]시간표시 있는 대사[{seconds}]'

    monkeypatch.setattr(moss_job, 'decode_torch', decode)
    doc = transcribe_moss(job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(),
                          lambda _: None, None, lambda *_: None, lambda *_: None, 'moss', 'stable')
    assert lengths == [360, 90, 112.5, 112.5, 112.5]
    assert doc.resume_data['complete'] and doc.resume_data['completed'] == [0, 1, 2, 3]
    assert len(doc.segments) == 4


def test_resume_retries_legacy_empty_window_without_reprocessing_later_saved_rows(job_fixture, monkeypatch):
    from yoho.resume import signature

    existing = Segment(34, 62, '이미 저장한 대화', 'A', text_edited=True)
    settings = signature(job_fixture, 'moss', 'ko', 2, '', memory_policy='stable')
    doc = Transcript(str(job_fixture), [existing], resume_data={
        'signature': settings, 'windows': [[0, 32], [32, 64]], 'completed': [0, 1],
        'empty_windows': [0], 'until': 64, 'complete': True})
    assert can_continue(doc.resume_data)
    calls = []

    def decode(_model, _tok, _processor, samples, prompt, *_):
        calls.append(len(samples)/16000)
        assert '禁止省略时间戳' in prompt
        return '[0][S01]복원된 대화[32]'

    monkeypatch.setattr('yoho.moss_job.decode_torch', decode)
    result = transcribe_moss(job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(),
                             lambda _: None, doc, lambda *_: None, lambda *_: None, 'moss', 'stable')
    assert calls == [32] and result.resume_data['completed'] == [0, 1]
    assert result.segments[1].id == existing.id and result.segments[1].text == existing.text
    assert not result.resume_data['empty_windows']


def test_persistently_invalid_window_stays_resumable_without_claiming_completion(job_fixture, monkeypatch):
    from copy import deepcopy
    from yoho import runtime

    monkeypatch.setattr(runtime, 'load_audio', lambda _: np.full(20*16000, .04, dtype=np.float32))
    calls, saves = [], []

    def decode(*_):
        calls.append(True)
        return '[S01]시간표시 없는 대사'

    monkeypatch.setattr('yoho.moss_job.decode_torch', decode)
    with pytest.raises(WindowOutputError, match='00:00:00–00:00:20'):
        transcribe_moss(job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(),
                        lambda doc: saves.append(deepcopy(doc)), None, lambda *_: None, lambda *_: None, 'moss', 'stable')
    latest = saves[-1]
    assert len(calls) == 2 and not latest.resume_data['completed'] and not latest.resume_data.get('complete')
    assert latest.resume_data['empty_windows'] == [0] and can_continue(latest.resume_data)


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
