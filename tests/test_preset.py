from pathlib import Path
from threading import Event
from types import SimpleNamespace
from copy import deepcopy
from PySide6.QtWidgets import QApplication
from yoho.preferences import Preferences
from yoho.dialogs import SettingsDialog
from yoho.app import MainWindow
from yoho.domain import Transcript, Segment
from yoho import engine, expressions
from yoho.moss import parse_output, relabel, link_group_speakers


def test_default_preset_reaches_the_transcription_call(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    prefs=Preferences()
    w=MainWindow(preferences=prefs)
    settings=SettingsDialog(prefs)
    assert not settings.expressions.isChecked() and not settings.filler_parentheses.isChecked()
    assert w.speaker_mode.currentData()=='fixed' and w.speaker_count.value()==2
    w.doc=Transcript(str(tmp_path/'recording.wav')); w.set_doc()
    received=[]
    monkeypatch.setattr(engine,'transcribe_session',lambda *a,**kw:received.append(kw))
    worker=SimpleNamespace(status=SimpleNamespace(emit=lambda _:None),
        progress=SimpleNamespace(emit=lambda _:None), speaker_progress=SimpleNamespace(emit=lambda *_:None),
        execution=SimpleNamespace(emit=lambda *_:None),
        cancel=Event())
    monkeypatch.setattr(w,'launch',lambda action,handler:action(worker))
    w.start_transcription()
    assert received[0]['num_speakers']==2
    assert received[0]['expressions'] is False and received[0]['language']=='ko'
    settings.expressions.setChecked(True)
    assert settings.value().expressions  # Feature remains available.
    settings.close(); w.dirty=False; w.close()


def test_conversation_only_finishes_without_expression_models(monkeypatch):
    doc=Transcript('audio.wav',[Segment(0,1,'음, 안녕하세요.','A'),Segment(1,2,'네.','B')],
        speaker_mode='fixed',requested_speakers=2,detected_speakers=2,processing_state='transcribing')
    def transcribe(*args,partial,progress,**kw):
        assert kw['num_speakers']==2
        partial(deepcopy(doc)); progress(100)
        return doc
    def unexpected(*a,**kw): raise AssertionError('Expression model used while OFF')
    monkeypatch.setattr(engine,'transcribe',transcribe)
    monkeypatch.setattr(expressions,'annotate',unexpected)
    monkeypatch.setattr(expressions,'ready',unexpected)
    events=[]
    result=engine.transcribe_session(Path('audio.wav'),num_speakers=2,language='ko',partial=lambda d:events.append(deepcopy(d)))
    assert result.processing_state=='complete'
    assert not result.expression_model and not result.expression_status
    assert events[-1].processing_state=='complete'
    assert all(d.processing_state!='expressions' for d in events)
    assert result.segments[0].text=='음, 안녕하세요.'


def test_missing_speaker_tags_keep_korean_words_and_times():
    raw='[0.2][S01]안녕하세요.[1.3][1.4]음, 그렇군요.[2.2][2.3][S02]맞아요.[3.4]'
    parts=parse_output(raw,4)
    assert [(s.start,s.end,s.text,s.speaker) for s in parts]==[
        (.2,1.3,'안녕하세요.','S01'),(1.4,2.2,'음, 그렇군요.','미지정'),(2.3,3.4,'맞아요.','S02')]
    relabel(parts)
    assert [s.speaker for s in parts]==['A','미지정','B']


def test_unexpected_worker_error_is_logged_with_preset(tmp_path,monkeypatch):
    import json
    from yoho.worker import Worker
    monkeypatch.setattr(Preferences,'path',staticmethod(lambda:tmp_path/'preferences.json'))
    def action(_): raise RuntimeError('test failure')
    worker=Worker(action,context={'speakers':2,'expressions':False,'filler_parentheses':False})
    messages=[]; worker.error.connect(messages.append)
    worker.run()
    log=json.loads((tmp_path/'logs/last-error.json').read_text(encoding='utf-8'))
    assert log['options']['speakers']==2 and log['options']['expressions'] is False
    assert 'test failure' in log['traceback'] and messages==['RuntimeError: test failure']


def test_missing_labels_are_linked_per_utterance_not_as_one_speaker():
    from yoho.diarization import Turn
    parts=parse_output('[0.1]첫 발화[1][1.1]두 번째 발화[2]',3)
    group=[(s,s.speaker) for s in parts]
    link_group_speakers(group,[Turn(0,1,'A'),Turn(1,3,'B')])
    assert [s.speaker for s in parts]==['A','B']
    assert [s.text for s in parts]==['첫 발화','두 번째 발화']


def test_local_recovery_keeps_word_level_speaker_changes(monkeypatch):
    import numpy as np
    from yoho import runtime
    from yoho.diarization import Turn
    from yoho.transcription_recovery import recover_window
    segment=SimpleNamespace(start=0,end=2,text=' 안녕하세요 네',words=[
        SimpleNamespace(start=0,end=.9,word=' 안녕하세요'),SimpleNamespace(start=1.1,end=2,word=' 네')])
    calls=[]
    model=SimpleNamespace(transcribe=lambda samples,**kw:(calls.append(kw) or iter([segment]),None))
    monkeypatch.setattr(engine,'ready',lambda *_:True)
    monkeypatch.setattr(runtime,'cached_model',lambda key,factory:model)
    parts=recover_window(np.zeros(32000,dtype=np.float32),'ko','',
        [Turn(0,1,'A'),Turn(1,2,'B')],Event())
    assert [(s.text,s.speaker) for s in parts]==[('안녕하세요','A'),('네','B')]
    assert calls[0]['language']=='ko' and calls[0]['word_timestamps']


def test_local_recovery_obeys_cancellation_before_loading_models(monkeypatch):
    import pytest
    from yoho.transcription_recovery import recover_window
    monkeypatch.setattr(engine,'ready',lambda *_:pytest.fail('Must not load after cancel'))
    cancel=Event(); cancel.set()
    with pytest.raises(engine.Cancelled):
        recover_window([],'ko','',[],cancel)


def test_first_recovered_window_is_published_before_full_speaker_analysis(tmp_path, monkeypatch):
    import numpy as np
    import torch
    from faster_whisper import vad
    from yoho import diarization, moss, runtime, transcription_language, transcription_recovery

    audio = tmp_path / 'sample.wav'
    audio.write_bytes(b'fixture')
    samples = np.zeros(40 * 16000, dtype=np.float32)
    published = []
    local_lengths = []
    global_turns = [diarization.Turn(0, 24, 'B'), diarization.Turn(25, 40, 'A')]

    def wait_for_speakers():
        assert published and published[0] == ([0], '복구된 첫 구간', '미지정')
        return global_turns

    task = SimpleNamespace(done=lambda: False, result=wait_for_speakers)
    executor = SimpleNamespace(submit=lambda _samples, _count: task)

    def local_diarize(chunk, count, *, cancel):
        assert count is None
        local_lengths.append(len(chunk) / 16000)
        return [diarization.Turn(0, 24, 'A')]

    def recover(_chunk, _language, _hotwords, turns, _cancel):
        assert len(turns) == 1 and turns[0].speaker == 'A'
        return [Segment(0, 2, '복구된 첫 구간', 'A')]

    def check_output(parts, *_args):
        if not local_lengths:
            raise transcription_recovery.WindowOutputError('first window is unusable')
        return parts

    model = SimpleNamespace(generate=lambda **_kwargs: torch.tensor([[0, 1]]))
    tokenizer = SimpleNamespace(decode=lambda *_args, **_kwargs: '[0.1][S01]두 번째 구간[1.9]')

    class Processor:
        def apply_chat_template(self, *_args, **_kwargs):
            return 'prompt'

        def __call__(self, **_kwargs):
            return {'input_ids': torch.tensor([[0]])}

    monkeypatch.setattr(moss, 'ready', lambda: True)
    monkeypatch.setattr(runtime, 'load_audio', lambda _path: samples)
    monkeypatch.setattr(runtime, 'device_spec', lambda: ('cpu', torch.float32))
    monkeypatch.setattr(runtime, 'cached_model', lambda *_args: (model, tokenizer, Processor()))
    monkeypatch.setattr(vad, 'get_speech_timestamps', lambda *_args, **_kwargs: [{'start': 0, 'end': len(samples)}])
    monkeypatch.setattr(transcription_language, 'repair_korean_output', check_output)
    monkeypatch.setattr(transcription_recovery, 'recover_window', recover)
    monkeypatch.setattr(diarization, 'diarize', local_diarize)

    def partial(doc):
        if doc.segments:
            first = doc.segments[0]
            published.append((list(doc.resume_data['completed']), first.text, first.speaker))

    result = moss._transcribe(audio, 'ko', 2, '', lambda _: None, lambda _: None, Event(), partial, executor)
    assert local_lengths == [25.0]
    assert result.resume_data['completed'] == [0, 1]
    assert [segment.speaker for segment in result.segments] == ['B', 'A']
    assert result.resume_data['turns_complete_audio']
