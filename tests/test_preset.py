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
    assert not settings.value().expressions and not settings.filler_parentheses.isChecked()
    assert w.speaker_mode.currentData()=='hint' and w.speaker_count.value()==2
    w.doc=Transcript(str(tmp_path/'recording.wav')); w.set_doc()
    received=[]
    monkeypatch.setattr(engine,'transcribe_session',lambda *a,**kw:received.append(kw))
    worker=SimpleNamespace(status=SimpleNamespace(emit=lambda _:None),
        progress=SimpleNamespace(emit=lambda _:None), speaker_progress=SimpleNamespace(emit=lambda *_:None),
        execution=SimpleNamespace(emit=lambda *_:None),
        cancel=Event())
    monkeypatch.setattr(w,'launch',lambda action,handler:action(worker))
    w.start_transcription()
    assert received[0]['num_speakers']==2 and received[0]['speaker_policy']=='hint'
    assert received[0]['key']==settings.value().engine
    assert received[0]['expressions'] is False and received[0]['language']=='ko'
    assert settings.value().memory_policy == received[0]['memory_policy'] == 'maximum'
    settings.close(); w.dirty=False; w.close()


def test_developer_switch_reveals_separate_engines_and_restores_general_choice(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr('yoho.moss_mlx.offered', lambda: False)
    monkeypatch.setattr('yoho.dialogs.parallel_preset_available', lambda: True)
    monkeypatch.setattr('yoho.preferences.parallel_preset_available', lambda: True)
    monkeypatch.setattr(Preferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    dialog = SettingsDialog(Preferences(engine='turbo-er'))
    dialog.show()
    app.processEvents()
    try:
        assert [dialog.engine.itemData(i) for i in range(dialog.engine.count())] == ['moss-only', 'turbo-er']
        assert dialog.developer_engine.isHidden() and dialog.value().engine == 'turbo-er'
        QTest.mouseClick(dialog.developer_mode, Qt.MouseButton.LeftButton)
        assert dialog.developer_engine.isVisible() and dialog.value().developer_mode
        assert [dialog.developer_engine.itemData(i) for i in range(dialog.developer_engine.count())] == [
            None, 'moss', 'moss-full-speakers', 'turbo']
        dialog.developer_engine.setCurrentIndex(dialog.developer_engine.findData('moss-full-speakers'))
        assert dialog.value().engine == 'moss-full-speakers' and dialog.memory_policy.isEnabled()
        assert not dialog.engine.isEnabled()
        dialog.value().save()
        reopened = SettingsDialog(Preferences.load())
        assert reopened.value().engine == 'moss-full-speakers' and reopened.engine.currentData() == 'turbo-er'
        reopened.developer_mode.setChecked(False)
        assert reopened.value().engine == 'turbo-er'
        reopened.close()
        QTest.keyClick(dialog.developer_mode, Qt.Key.Key_Space)
        assert dialog.developer_engine.isHidden() and dialog.engine.isEnabled()
        assert dialog.value().engine == 'turbo-er' and not dialog.value().developer_mode
        assert not dialog.memory_policy.isEnabled()
    finally:
        dialog.close()


def test_saved_developer_presets_are_active_only_with_developer_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(Preferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    monkeypatch.setattr('yoho.moss_mlx.offered', lambda: False)
    monkeypatch.setattr('yoho.preferences.parallel_preset_available', lambda: False)
    for key in ('moss', 'moss-full-speakers', 'turbo'):
        Preferences(engine=key).save()
        assert Preferences.load().engine == 'moss-only'
        Preferences(engine=key, developer_mode=True).save()
        assert Preferences.load().engine == key
    Preferences(engine='turbo-er').save()
    assert Preferences.load().engine == 'moss-only'

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr('yoho.moss_mlx.offered', lambda: True)
    monkeypatch.setattr('yoho.dialogs.parallel_preset_available', lambda: False)
    dialog = SettingsDialog(Preferences(engine='moss-mlx', developer_mode=True))
    assert dialog.engine.count() == 1 and dialog.engine.currentData() == 'moss-only-mlx'
    assert dialog.developer_engine.currentData() == 'moss-mlx' and dialog.value().engine == 'moss-mlx'
    dialog.developer_mode.setChecked(False)
    assert dialog.value().engine == 'moss-only-mlx'
    dialog.close()
    app.processEvents()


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
