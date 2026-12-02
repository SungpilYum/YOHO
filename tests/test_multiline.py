import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor, QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit
from yoho.app import MainWindow
from yoho.domain import Transcript, Segment
from yoho.preferences import Preferences
from yoho.workspace import fingerprint


def pump(app):
    for _ in range(6):app.processEvents();QTest.qWait(10)


@pytest.fixture
def view(tmp_path,monkeypatch):
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(Preferences,'path',staticmethod(lambda:tmp_path/'prefs.json'))
    w=MainWindow(preferences=Preferences(transcript_font_px=24))
    audio=tmp_path/'audio.wav';audio.write_bytes(b'fixture audio')
    w.doc=Transcript(str(audio),[Segment(0,5,'자동 줄바꿈을 확인하는 긴 대화입니다. '*12,'A'),Segment(5,6,'다음 대화','B')])
    w.workspace.audio=audio;w.workspace.identity=fingerprint(audio);w.workspace.create_work(w.doc)
    w.set_doc();w.show();pump(app);w.play_segment=lambda row:None
    yield app,w
    w.table.itemDelegate().commit_active();w.close();pump(app)


def test_visual_line_arrow_motion_and_newline_navigation(view):
    app,w=view
    w.begin_correction(w.doc.segments[0].id,3);pump(app)
    e=w.table.itemDelegate().active_editor
    assert isinstance(e,QPlainTextEdit) and e.document().firstBlock().layout().lineCount()>1
    e.setCursorPosition(0)
    QTest.keyClick(e,Qt.Key.Key_Down);pump(app)
    line=e.textCursor().block().layout().lineForTextPosition(e.cursorPosition()).lineNumber()
    assert line==1 and w.table.currentRow()==0
    QTest.keyClick(e,Qt.Key.Key_Up);pump(app)
    assert e.cursorPosition()==0
    e.setText('첫 줄');e.setCursorPosition(3)
    QTest.keyClick(e,Qt.Key.Key_Return,Qt.KeyboardModifier.ControlModifier)
    e.insertPlainText('둘째 줄');pump(app)
    assert e.text()=='첫 줄\n둘째 줄' and w.table.currentRow()==0
    QTest.keyClick(e,Qt.Key.Key_Return);pump(app)
    assert w.doc.segments[0].text=='첫 줄\n둘째 줄' and w.table.currentRow()==1
    QTest.keyClick(w.table.itemDelegate().active_editor,Qt.Key.Key_Return,Qt.KeyboardModifier.ShiftModifier);pump(app)
    assert w.table.currentRow()==0 and w.table.itemDelegate().active_editor.text()=='첫 줄\n둘째 줄'


def test_growing_editor_cursor_scroll_and_multiline_draft_restore(view):
    app,w=view
    w.begin_correction(w.doc.segments[1].id,4);pump(app)
    e=w.table.itemDelegate().active_editor
    e.setText('웃음\n대답을 망설이며\n눈물을 참는 듯');e.setSelection(4,7);pump(app)
    selected=e.selectedText();position=e.cursorPosition()
    assert w.save_work()
    doc,ui,_,_=w.workspace.store.load(w.workspace.path)
    assert ui['cell']['draft']==e.text() and ui['cell']['cursor']==position
    w.table.itemDelegate().close_active();pump(app)
    w.workspace.restore_view(ui);pump(app)
    e=w.table.itemDelegate().active_editor
    assert e.selectedText()==selected and e.cursorPosition()==position and e.text()==ui['cell']['draft']
    e.setText('긴 대화 '*300);e.moveCursor(QTextCursor.MoveOperation.End);pump(app)
    assert w.table.rowHeight(1)<=max(140,w.table.viewport().height()-8)
    assert e.cursorRect().bottom()<=e.viewport().height()+1
    assert e.horizontalScrollBar().maximum()==0
    w.zoom_transcript(2);pump(app)
    assert e.cursorPosition()==len(e.text()) and e.cursorRect().bottom()<=e.viewport().height()+1


def test_multiline_ime_draft_and_escape(view):
    app,w=view
    w.begin_correction(w.doc.segments[1].id,3);pump(app)
    e=w.table.itemDelegate().active_editor
    e.setText('첫 줄\n다음');e.setCursorPosition(6)
    QApplication.sendEvent(e,QInputMethodEvent('한',[]))
    assert w.save_work()
    ui=w.workspace.store.load(w.workspace.path)[1]
    assert ui['cell']['draft']=='첫 줄\n다음한'
    commit=QInputMethodEvent();commit.setCommitString('한');QApplication.sendEvent(e,commit)
    QTest.keyClick(e,Qt.Key.Key_Escape);pump(app)
    assert w.doc.segments[1].text=='다음 대화'
