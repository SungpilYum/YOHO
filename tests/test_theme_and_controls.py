import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from copy import deepcopy
from types import SimpleNamespace
from threading import Event
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPalette
from yoho.app import MainWindow
from yoho.domain import Transcript,Segment
from yoho.preferences import Preferences
from yoho.dialogs import SettingsDialog
from yoho.theme import revision_color


def test_theme_colors_save_reload_and_settings_preserve_both_modes(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(Preferences,'path',staticmethod(lambda:tmp_path/'preferences.json'))
    pref=Preferences(theme='dark',light_ai='#112233',light_user='#334455',dark_ai='#ddeeff',dark_user='#88bbff')
    pref.save();assert Preferences.load()==pref
    dialog=SettingsDialog(pref);assert dialog.value()==pref
    dialog.reset_colors();assert dialog.value().dark_ai==Preferences().dark_ai
    dialog.close()


def test_theme_switch_preserves_draft_and_custom_foreground(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(Preferences,'path',staticmethod(lambda:tmp_path/'preferences.json'))
    w=MainWindow(preferences=Preferences(dark_user='#99ccff'),workspace_enabled=False)
    try:
        w.doc=Transcript('a.wav',[Segment(0,1,'원문','A')]);w.set_doc();w.show();app.processEvents()
        w.begin_correction(w.doc.segments[0].id,3)
        editor=w.table.itemDelegate().active_editor;editor.setText('입력 중 초안');editor.setCursorPosition(3)
        w.theme_toggle.setChecked(True);app.processEvents()
        assert editor is w.table.itemDelegate().active_editor and editor.text()=='입력 중 초안' and editor.cursorPosition()==3
        assert '#99ccff' in editor.styleSheet()
        assert app.palette().color(QPalette.ColorRole.Window).name()=='#171c23'
        w.table.itemDelegate().commit_active();assert revision_color(w.doc.segments[0],3,w.preferences).name()=='#99ccff'
        w.table.itemDelegate().close_active()
        assert Preferences.load().theme=='dark'
    finally:w.dirty=False;w.close();app.processEvents()


def test_four_action_slots_and_stopping_does_not_start_another_job():
    app=QApplication.instance() or QApplication([])
    w=MainWindow(preferences=Preferences(),workspace_enabled=False)
    try:
        assert [b.text() for b in (w.transcribe_btn,w.resume_transcription_btn,w.speaker_analyze_btn,w.export_btn)]==['시작','전사 이어서','화자 분석','내보내기']
        assert not w.resume_transcription_btn.isEnabled() and not w.speaker_analyze_btn.isEnabled()
        worker=SimpleNamespace(cancel=Event());w.worker=worker;w.transcribe_btn.setEnabled(True);w.transcribe_btn.click()
        assert worker.cancel.is_set() and not w.transcribe_btn.isEnabled()
    finally:w.worker=None;w.close();app.processEvents()


def test_late_manual_result_keeps_live_user_speaker_and_text_edits():
    from yoho.revisions import edit
    app=QApplication.instance() or QApplication([])
    w=MainWindow(preferences=Preferences(),workspace_enabled=False)
    try:
        w.doc=Transcript('a.wav',[Segment(0,1,'원문','A')]);w.set_doc();result=deepcopy(w.doc)
        result.segments[0].speaker='B'
        edit(w.doc.segments[0],'speaker','C');edit(w.doc.segments[0],'text','분석 중 사용자 수정')
        w.speakers_analyzed(result)
        assert w.doc.segments[0].speaker=='C' and w.doc.segments[0].text=='분석 중 사용자 수정'
        assert w.doc.segments[0].versions['speaker']['ai']=='B'
    finally:w.dirty=False;w.close();app.processEvents()
