import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtCore import Qt, QPoint, QPointF
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from yoho.app import MainWindow
from yoho.domain import Transcript, Segment
from yoho.preferences import Preferences
from yoho.workspace import fingerprint
from yoho.dialogs import ExportDialog


def pump(app):
    for _ in range(6):
        app.processEvents(); QTest.qWait(5)


@pytest.fixture
def view(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(Preferences,'path',staticmethod(lambda:tmp_path/'prefs.json'))
    w=MainWindow(preferences=Preferences())
    w.doc=Transcript(str(tmp_path/'audio.wav'),[
        Segment(i,i+1,'대화 '+str(i)+(' 긴 대화입니다.'*50 if i==14 else ''),'A' if i%2 else 'B') for i in range(45)])
    w.set_doc();w.show();pump(app)
    w.play_segment=lambda row:None
    yield app,w,tmp_path
    w.table.itemDelegate().commit_active(); w.dirty=False;w.close();pump(app)


def test_enter_shift_enter_tab_keep_user_chosen_pixel_position(view):
    app,w,_=view
    scroll = w.table.verticalScrollBar()
    scroll.setValue(scroll.value() + w.table.rowViewportPosition(11) - 55)
    pump(app)
    w.begin_correction(w.doc.segments[11].id,3);pump(app)
    chosen=w.table.rowViewportPosition(11)
    assert 0 < chosen < w.table.viewport().height() - w.table.rowHeight(11)
    for row in (12,13,14,15,16):
        QTest.keyClick(w.table.itemDelegate().active_editor,Qt.Key.Key_Return);pump(app)
        assert w.table.currentRow()==row
        expected=max(0,min(chosen,w.table.viewport().height()-w.table.rowHeight(row)))
        assert abs(w.table.rowViewportPosition(row)-expected)<=1
        # Oversized rows prioritize visibility; subsequent navigation adopts that location.
        chosen=w.table.rowViewportPosition(row)
    QTest.keyClick(w.table.itemDelegate().active_editor,Qt.Key.Key_Return,Qt.KeyboardModifier.ShiftModifier);pump(app)
    assert w.table.currentRow()==15 and abs(w.table.rowViewportPosition(15)-chosen)<=1
    before=w.table.verticalScrollBar().value()
    QTest.keyClick(w.table.itemDelegate().active_editor,Qt.Key.Key_Tab);pump(app)
    assert w.table.currentColumn()==4 and w.table.verticalScrollBar().value()==before


def wheel(widget,delta,ctrl=True):
    event=QWheelEvent(QPointF(20,20),QPointF(widget.mapToGlobal(QPoint(20,20))),QPoint(),QPoint(0,delta),
        Qt.MouseButton.NoButton,Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,False)
    QApplication.sendEvent(widget,event)


def test_ctrl_wheel_zoom_keeps_draft_cursor_and_saves_preference(view):
    app,w,_=view
    w.begin_correction(w.doc.segments[10].id,3);pump(app)
    editor=w.table.itemDelegate().active_editor
    editor.setText('아직 확정하지 않은 입력');editor.setCursorPosition(4)
    y=w.table.rowViewportPosition(10)
    wheel(editor,120);pump(app)
    assert w.preferences.transcript_font_px==17 and editor.cursorPosition()==4
    assert editor.text()=='아직 확정하지 않은 입력' and '17px' in editor.styleSheet()
    assert abs(w.table.rowViewportPosition(10)-y)<=1
    wheel(w.table.viewport(),-120);pump(app)
    assert w.preferences.transcript_font_px==16
    wheel(w.table.viewport(),-120,False);pump(app)
    assert w.preferences.transcript_font_px==16
    w.zoom_transcript(100);assert w.preferences.transcript_font_px==30
    w.zoom_transcript(-100);assert w.preferences.transcript_font_px==12
    w.save_font_preference();assert Preferences.load().transcript_font_px==12


def test_simple_controls_and_export_defaults(view):
    _,w,_=view
    assert not w.speaker_auto.isChecked() and w.speaker_count.value()==2
    assert w.speaker_mode.isHidden() and w.expressions_btn.isHidden()
    w.speaker_auto.setChecked(True)
    assert w.speaker_mode.currentData()=='auto' and not w.speaker_count.isEnabled()
    w.speaker_mode.setCurrentIndex(w.speaker_mode.findData('fixed'))
    assert not w.speaker_auto.isChecked() and w.speaker_count.isEnabled()
    d=ExportDialog()
    assert d.format.currentData()=='counseling' and not d.timestamps.isChecked()
    assert d.merge_consecutive.isChecked() and d.number_speakers.isChecked()
    d.close()


def test_restart_no_is_default_and_yes_saves_edits_as_previous_work(view,monkeypatch):
    app,w,tmp=view
    audio=tmp/'audio.wav';audio.write_bytes(b'test audio')
    w.workspace.audio=audio;w.workspace.identity=fingerprint(audio)
    w.workspace.create_work(w.doc)
    old=w.workspace.path
    w.begin_correction(w.doc.segments[2].id,3);pump(app)
    w.table.itemDelegate().active_editor.setText('재시작 전 교정')
    launches=[];questions=[]
    monkeypatch.setattr(w,'launch',lambda *args:launches.append(args))
    def no(*args):
        questions.append(args)
        return QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox,'question',no)
    w.start_transcription()
    assert not launches and w.workspace.path==old and len(w.doc.segments)==45
    assert questions[-1][-1]==QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox,'question',lambda *args:QMessageBox.StandardButton.Yes)
    w.start_transcription();pump(app)
    assert len(launches)==1 and w.workspace.path!=old
    assert len(w.doc.segments)==1 and w.doc.segments[0].revision_unmatched
    assert w.doc.segments[0].text=='재시작 전 교정'
    saved=w.workspace.store.load(old)[0]
    assert saved.segments[2].text=='재시작 전 교정' and saved.segments[2].text_edited


def test_restart_aborts_if_current_work_cannot_be_saved(view,monkeypatch):
    app,w,tmp=view
    audio=tmp/'audio.wav';audio.write_bytes(b'test audio')
    w.workspace.audio=audio;w.workspace.identity=fingerprint(audio)
    w.workspace.create_work(w.doc);w.workspace.flush()
    old=w.workspace.path
    launches=[];errors=[]
    monkeypatch.setattr(w,'launch',lambda *args:launches.append(args))
    monkeypatch.setattr(w,'show_error',errors.append)
    monkeypatch.setattr(QMessageBox,'question',lambda *args:QMessageBox.StandardButton.Yes)
    original=w.workspace.store.save
    def fail(*args,**kwargs):raise OSError('disk full')
    monkeypatch.setattr(w.workspace.store,'save',fail)
    w.start_transcription();pump(app)
    assert not launches and w.workspace.path==old and len(w.doc.segments)==45 and errors
    monkeypatch.setattr(w.workspace.store,'save',original)


def test_background_refresh_and_new_selection_keep_chosen_position(view):
    app,w,_=view
    w.table.verticalScrollBar().setValue(600);pump(app)
    w.begin_correction(w.doc.segments[11].id,3);pump(app)
    editor=w.table.itemDelegate().active_editor
    editor.setText('편집 중 초안');editor.setCursorPosition(3)
    y=w.table.rowViewportPosition(11)
    w.doc.segments[1].text='이전 구간이 길어짐 '*40
    w.refresh_table();pump(app)
    assert abs(w.table.rowViewportPosition(11)-y)<=1
    assert editor.text()=='편집 중 초안' and editor.cursorPosition()==3
    w.table.itemDelegate().commit_active();w.table.itemDelegate().close_active();pump(app)
    w.table.verticalScrollBar().setValue(w.table.verticalScrollBar().value()+80);pump(app)
    w.begin_correction(w.doc.segments[12].id,3);pump(app)
    y=w.table.rowViewportPosition(12)
    QTest.keyClick(w.table.itemDelegate().active_editor,Qt.Key.Key_Return);pump(app)
    assert abs(w.table.rowViewportPosition(13)-y)<=1
