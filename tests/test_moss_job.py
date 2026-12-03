from threading import Event

import numpy as np
import pytest

from yoho.domain import Segment
from yoho.moss_job import merge_window, transcribe_moss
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
    return audio


def test_oom_resplits_with_only_moss_and_committable_windows(job_fixture, monkeypatch):
    from yoho import moss_job

    lengths = []
    snapshots = []

    def decode(_model, _tokenizer, _processor, samples, _prompt, _cancel, _limit, draft, *_):
        seconds = len(samples) / 16000
        lengths.append(seconds)
        if len(lengths) == 1:
            raise MemoryError('test allocation')
        raw = f'[0][S01]여기까지 첫 사람의 말입니다[5][5][S02]이어지는 대화입니다[{seconds}]'
        draft(raw)
        return raw

    monkeypatch.setattr(moss_job, 'decode_torch', decode)
    doc = transcribe_moss(job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(),
                         lambda value: snapshots.append((list(value.resume_data['completed']),
                                                         can_continue(value.resume_data))),
                         None, lambda *_: None, lambda *_: None, 'moss', 'stable')
    assert lengths == [64, 32, 40]
    assert doc.resume_data['complete'] and doc.resume_data['completed'] == [0, 1]
    assert ([0], True) in snapshots and len({part.id for part in doc.segments}) == len(doc.segments)
    assert doc.diarization_model == 'MOSS'


def test_incomplete_whole_recording_is_saved_as_draft(job_fixture, monkeypatch):
    from yoho import moss_job

    snapshots = []
    monkeypatch.setattr(moss_job, 'decode_torch', lambda *_: '[0][S01]완료된 대사입니다[4]')
    with pytest.raises(WindowOutputError):
        transcribe_moss(job_fixture, 'ko', 2, '', lambda _: None, lambda _: None, Event(),
                        snapshots.append, None, lambda *_: None, lambda *_: None, 'moss', 'stable')
    latest = snapshots[-1]
    assert latest.segments[0].text == '완료된 대사입니다' and latest.resume_data['until'] == 4
    assert not latest.resume_data['completed'] and not can_continue(latest.resume_data)
