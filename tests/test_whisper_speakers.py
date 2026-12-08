from copy import deepcopy
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from yoho import engine, runtime, whisper_backend, whisper_speakers
from yoho.domain import Segment, Transcript
from yoho.resume import can_continue
from yoho.speaker_embedding import pack


def speaker_vector(index):
    return pack(np.eye(2, 512, dtype=np.float32)[int(index)])


def test_pause_splits_whisper_text_before_it_is_editable():
    words = [SimpleNamespace(start=a, end=b, word=w) for a, b, w in
             [(0, 1, ' 첫'), (1, 2, ' 말.'), (3, 4, ' 다음'), (4, 5, ' 말.')]]
    row = SimpleNamespace(start=0, end=5, text=' 첫 말. 다음 말.', words=words)
    result = whisper_speakers.dialogue_rows(row, 12)
    assert [(s.start, s.end, s.text) for s in result] == [(12, 14, '첫 말.'), (15, 17, '다음 말.')]
    row.text += ' 남은 대사'
    assert whisper_speakers.dialogue_rows(row, 12)[0].text == '첫 말. 다음 말. 남은 대사'


def test_parallel_preset_streams_and_resumes_using_cached_vectors(tmp_path, monkeypatch):
    audio = tmp_path / 'conversation.wav'
    audio.write_bytes(b'fixture-wave')
    embedding = tmp_path / 'embedding.onnx'
    embedding.touch()
    waveform = np.repeat(np.array([.1, .2, .1, .2], dtype=np.float32), 3 * 16000)
    monkeypatch.setattr(whisper_speakers, 'model_path', lambda: tmp_path)
    monkeypatch.setattr(runtime, 'load_audio', lambda _: waveform)
    monkeypatch.setattr(engine, 'ready', lambda key: key == 'turbo')
    monkeypatch.setattr(engine, 'prepare_whisper', lambda _: object())
    batches = []
    pending = []

    class Worker:
        def submit(self, batch):
            batches.append(tuple(batch))
            pending.append({key: [speaker_vector(clip[0] > .15) for clip in clips] for key, clips in batch.items()})

        def result(self, wait):
            return pending.pop(0)

    resident = SimpleNamespace(prepare=lambda *_: Worker(), close=pending.clear, submissions=0)
    cancel, snapshots = Event(), []

    def speech(_model, _device, samples, *_):
        if len(samples) == len(waveform):
            yield SimpleNamespace(start=0, end=3, text='첫 발화'), 'ko'
            assert batches and snapshots[-1].segments
            yield SimpleNamespace(start=3, end=6, text='둘째 발화'), 'ko'
            cancel.set()
            yield SimpleNamespace(start=6, end=9, text='미확정'), 'ko'
        else:
            assert len(samples) == 6 * 16000
            yield SimpleNamespace(start=0, end=3, text='셋째 발화'), 'ko'
            yield SimpleNamespace(start=3, end=6, text='마지막 발화'), 'ko'

    monkeypatch.setattr(whisper_backend, 'segments', speech)
    settings = dict(key='turbo-er', num_speakers=2, speaker_policy='hint', whisper_device='cuda', embedding=resident)
    with pytest.raises(engine.Cancelled):
        engine.transcribe(audio, cancel=cancel, partial=lambda doc: snapshots.append(deepcopy(doc)), **settings)
    saved = snapshots[-1]
    first, second = saved.segments
    assert saved.resume_data['until'] == 6 and can_continue(saved.resume_data)
    assert 'vectors' in saved.resume_data['parallel_speakers']['rows'][first.id]
    calls_before_resume = len(batches)
    snapshots.clear()
    doc = engine.transcribe(audio, resume=saved, partial=lambda doc: snapshots.append(deepcopy(doc)), **settings)
    assert [row.speaker for row in doc.segments] == ['A', 'B', 'A', 'B']
    assert [row.id for row in doc.segments[:2]] == [first.id, second.id]
    assert all(first.id not in batch for batch in batches[calls_before_resume:])
    assert doc.resume_data['parallel_speaker_report']['silhouette'] == 1
    assert snapshots[-1].resume_data['parallel_progress']['phase'] == 'clustering'
    assert doc.resume_data['complete'] and not can_continue(doc.resume_data)


def test_ambiguous_and_short_audio_warns_without_assigning_a_whole_mixed_row():
    from yoho.review_warnings import visible_warning

    doc = Transcript('audio', [Segment(0, 3, '첫 사람'), Segment(3, 6, '둘째 사람'),
                               Segment(6, 14, '두 사람이 포함됨'), Segment(14, 14.4, '짧은 대사')])
    clips = ([speaker_vector(0)], [speaker_vector(1)], [speaker_vector(0), speaker_vector(1)], [])
    evidence = {row.id: {'vectors': values} for row, values in zip(doc.segments, clips)}
    whisper_speakers.finish_speakers(doc, evidence, 2, False)
    assert [row.speaker for row in doc.segments] == ['A', 'B', '미지정', '미지정']
    assert [bool(visible_warning(row, 2)) for row in doc.segments] == [False, False, True, True]
    assert doc.resume_data['parallel_speaker_report']['review_rows'] == 2
