from copy import deepcopy
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from yoho import engine, runtime, whisper_backend, wpe
from yoho.domain import Segment, Transcript
from yoho.resume import can_continue
from yoho.review_warnings import acknowledge, visible_warning
from yoho.revisions import edit
from yoho.wpe_speakers import SpeakerTimeline


def test_wpe_only_marks_rule_assigned_speakers_and_keeps_manual_edits(tmp_path):
    first = Segment(0, 2, '첫 말')
    assigned = Segment(3, 4, '다음 말')
    manual = Segment(5, 6, '수정한 대사')
    edit(manual, 'speaker', 'C')
    doc = Transcript('audio.wav', segments=[first, assigned, manual], resume_data={
        'wpe_words': {first.id: [(0., 1., '첫'), (1., 2., ' 말')]}
    })
    votes = np.zeros((600, 2))
    votes[300:400, 1] = .3
    timeline = SpeakerTimeline([(0, 2, 'A')], [(0, 2, 'A')], votes)
    wpe.attach_speakers(doc, timeline)
    assert [(s.id, s.text, s.speaker) for s in doc.segments] == [
        (first.id, '첫 말', 'A'), (assigned.id, '다음 말', 'B'), (manual.id, '수정한 대사', 'C')]
    path = tmp_path / 'review.yoho'
    doc.save(path)
    loaded = Transcript.load(path)
    assert [visible_warning(row, 2) for row in loaded.segments] == ['', wpe.PROVISIONAL, '']
    assert acknowledge(loaded.segments[1], 'speaker') and not visible_warning(loaded.segments[1], 2)


def test_wpe_resumes_saved_asr_and_analyzes_whole_recording(tmp_path, monkeypatch):
    path = tmp_path / 'audio.wav'
    path.write_bytes(b'fixture')
    cancel = Event()
    audio = np.zeros(160000, dtype=np.float32)
    asr_input, counters, saved, actual = [], [], [], []
    monkeypatch.setattr(engine, 'ready', lambda key: key == 'turbo')
    monkeypatch.setattr(engine, 'prepare_whisper', lambda _device: object())
    monkeypatch.setattr(runtime, 'load_audio', lambda _path: audio)

    def analysis(samples, count, fixed, _cancel, progress):
        counters.append((len(samples), count, fixed))
        progress(90)
        return SpeakerTimeline([(0., 2., 'A')], [(0., 2., 'A')], np.zeros((1000, 1)))

    def transcribed_rows(_model, _device, samples, _language, _hotwords, stop):
        asr_input.append(len(samples))
        yield SimpleNamespace(start=0. if len(asr_input) == 1 else .3, end=2., text='말', words=[]), 'ko'
        if len(asr_input) == 1:
            stop.set()
            engine.check_cancel(stop)

    monkeypatch.setattr(whisper_backend, 'segments', transcribed_rows)
    monkeypatch.setattr(wpe, 'cached_model', lambda *_: SimpleNamespace(analyze=analysis))

    options = dict(key=whisper_backend.WPE_PRESET, language='ko', num_speakers=2, cancel=cancel,
                   whisper_device='cuda', execution=lambda *args: actual.append(args),
                   partial=lambda doc: saved.append(deepcopy(doc)))
    with pytest.raises(engine.Cancelled):
        engine.transcribe(path, speaker_policy='fixed', **options)
    checkpoint = saved[-1]
    assert can_continue(checkpoint.resume_data) and checkpoint.resume_data['until'] == 2
    cancel.clear()
    result = engine.transcribe(path, resume=checkpoint, **options)
    assert result.segments[0].id == checkpoint.segments[0].id
    assert asr_input == [160000, 128000]
    assert counters == [(160000, 2, True)] * 2
    assert ('asr', 'turbo', 'cuda') in actual and ('speakers', 'wpe-speakers', 'cpu') in actual
    assert result.resume_data['complete'] and 'wpe_words' not in result.resume_data
    assert [r.speaker for r in result.segments] == ['A', 'A']
    assert [bool(visible_warning(r, 2)) for r in result.segments] == [False, True]
