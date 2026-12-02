import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from copy import deepcopy
import json
import time
import pytest
from PySide6.QtCore import Qt, QEvent, QPoint
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QPlainTextEdit,QComboBox
from yoho.app import MainWindow
from yoho.domain import Transcript,Segment
from yoho.preferences import Preferences


def pump(app):
    for _ in range(5): app.processEvents(); QTest.qWait(5)


@pytest.fixture
def window(tmp_path):
    app=QApplication.instance() or QApplication([])
    w=MainWindow(preferences=Preferences())
    w.doc=Transcript(str(tmp_path/'audio.wav'),[
        Segment(0,2,'첫 발화','A'),Segment(2,4,'둘째 발화','B'),Segment(4,6,'셋째 발화','A')],
        speaker_mode='fixed',requested_speakers=2,detected_speakers=2)
    w.set_doc();w.show();pump(app)
    played=[]
    w.play_segment=lambda row:played.append(row)
    yield app,w,played
    w.table.itemDelegate().commit_active()
    w.dirty=False;w.close();pump(app)


def editor(w):
    return w.table.itemDelegate().active_editor


def press(app,w,key,mods=Qt.KeyboardModifier.NoModifier):
    QTest.keyClick(editor(w) or w.table,key,mods);pump(app)


def test_content_double_click_plays_and_edits(window):
    app,w,played=window
    rect=w.table.visualItemRect(w.table.item(0,3))
    QTest.mouseClick(w.table.viewport(),Qt.MouseButton.LeftButton,pos=rect.center())
    QTest.mouseDClick(w.table.viewport(),Qt.MouseButton.LeftButton,pos=rect.center());pump(app)
    assert isinstance(editor(w),QPlainTextEdit)
    assert editor(w).segment_id==w.doc.segments[0].id and played==[0]
    assert not w.dirty


def test_enter_commits_moves_down_and_replays_each_new_row(window):
    app,w,played=window
    w.begin_correction(w.doc.segments[0].id,3,play=True);pump(app)
    editor(w).setText('교정한 첫 발화')
    press(app,w,Qt.Key.Key_Return)
    assert w.doc.segments[0].text=='교정한 첫 발화' and w.doc.segments[0].text_edited
    assert (w.table.currentRow(),w.table.currentColumn())==(1,3)
    assert editor(w).text()=='둘째 발화'
    press(app,w,Qt.Key.Key_Return)
    assert w.table.currentRow()==2 and played==[0,1,2]
    assert not w.doc.segments[1].text_edited  # Listening only is not an edit.
    press(app,w,Qt.Key.Key_Return)
    assert w.table.currentRow()==2 and w.table.rowCount()==3 and played==[0,1,2]
    press(app,w,Qt.Key.Key_Return,Qt.KeyboardModifier.ShiftModifier)
    assert (w.table.currentRow(),w.table.currentColumn())==(1,3) and played[-1]==1


def test_tab_stays_in_row_and_in_editable_columns(window):
    app,w,played=window
    w.begin_correction(w.doc.segments[0].id,3,play=True);pump(app)
    editor(w).setText('수정')
    press(app,w,Qt.Key.Key_Tab)
    assert (w.table.currentRow(),w.table.currentColumn())==(0,4)
    editor(w).setText('(사용자 관찰)')
    press(app,w,Qt.Key.Key_Backtab,Qt.KeyboardModifier.ShiftModifier)
    assert w.doc.segments[0].expression=='(사용자 관찰)'
    assert w.table.currentColumn()==3
    press(app,w,Qt.Key.Key_Backtab,Qt.KeyboardModifier.ShiftModifier)
    assert w.table.currentColumn()==2 and isinstance(editor(w),QComboBox)
    press(app,w,Qt.Key.Key_Backtab,Qt.KeyboardModifier.ShiftModifier)
    assert w.table.currentColumn()==2 and played==[0]
    press(app,w,Qt.Key.Key_Tab);press(app,w,Qt.Key.Key_Tab);press(app,w,Qt.Key.Key_Tab)
    assert w.table.currentColumn()==4 and w.table.currentRow()==0 and played==[0]
    press(app,w,Qt.Key.Key_Return)
    assert (w.table.currentRow(),w.table.currentColumn())==(1,4) and played[-1]==1


def test_inline_speaker_edit_survives_stream_and_project(window,tmp_path):
    app,w,played=window
    before=deepcopy(w.doc)
    w.begin_correction(w.doc.segments[0].id,2);pump(app)
    editor(w).setCurrentIndex(editor(w).findData('B'))
    press(app,w,Qt.Key.Key_Tab)
    assert w.doc.segments[0].speaker=='B' and w.doc.segments[0].speaker_edited
    assert not w.table.item(0,2).icon().isNull()
    w.apply_partial(before)
    assert w.doc.segments[0].speaker=='B'
    assert editor(w).column==3
    path=tmp_path/'session.yoho.json';w.doc.save(path)
    reopened=Transcript.load(path)
    assert reopened.segments[0].speaker=='B' and reopened.segments[0].speaker_edited
    assert json.loads(path.read_text(encoding='utf-8'))['version']==5
    before.save(path)
    data=json.loads(path.read_text(encoding='utf-8'));data['version']=3
    for segment in data['segments']:segment.pop('speaker_edited')
    path.write_text(json.dumps(data),encoding='utf-8')
    assert not Transcript.load(path).segments[0].speaker_edited


def test_composition_is_confirmed_before_navigation(window):
    app,w,played=window
    w.begin_correction(w.doc.segments[0].id,3);pump(app)
    active=editor(w)
    QApplication.sendEvent(active,QInputMethodEvent('한',[]))
    assert active.composing
    press(app,w,Qt.Key.Key_Return)
    assert editor(w) is active and w.table.currentRow()==0
    commit=QInputMethodEvent();commit.setCommitString('한국')
    QApplication.sendEvent(active,commit)
    press(app,w,Qt.Key.Key_Return)
    assert '한국' in w.doc.segments[0].text and w.table.currentRow()==1


def test_escape_discards_pending_change_and_save_commits_pending_change(window,tmp_path):
    app,w,played=window
    w.begin_correction(w.doc.segments[0].id,3);pump(app)
    editor(w).setText('취소할 수정');press(app,w,Qt.Key.Key_Escape)
    assert w.doc.segments[0].text=='첫 발화' and not w.doc.segments[0].text_edited
    w.begin_correction(w.doc.segments[0].id,3);pump(app)
    editor(w).setText('저장할 수정')
    w.project_path=tmp_path/'saved.yoho.json'
    assert w.save_project()
    assert Transcript.load(w.project_path).segments[0].text=='저장할 수정'


def test_popup_speaker_choice_enter_commits_then_moves_down(window):
    app,w,played=window
    w.begin_correction(w.doc.segments[0].id,2);pump(app)
    combo=editor(w)
    combo.showPopup();pump(app)
    choice=combo.findData('B')
    combo.view().setCurrentIndex(combo.model().index(choice,0))
    QTest.keyClick(combo.view(),Qt.Key.Key_Return);pump(app)
    assert w.doc.segments[0].speaker=='B' and w.doc.segments[0].speaker_edited
    assert (w.table.currentRow(),w.table.currentColumn())==(1,2) and played==[1]


def test_pending_edit_tracks_segment_identity_after_reordered_snapshot(window):
    app,w,played=window
    target=w.doc.segments[0].id
    w.begin_correction(target,3);pump(app)
    editor(w).setText('ID로 보존한 교정')
    incoming=deepcopy(w.doc);incoming.segments.reverse()
    w.apply_partial(incoming)
    press(app,w,Qt.Key.Key_Return)
    assert w.doc.segments[2].id==target and w.doc.segments[2].text=='ID로 보존한 교정'
    assert w.doc.segments[0].text=='셋째 발화' and w.table.currentRow()==2


def test_background_updates_other_cells_without_resetting_active_editor(window):
    app,w,played=window
    w.begin_correction(w.doc.segments[0].id,3);pump(app)
    active=editor(w);active.setText('작성 중인 교정')
    incoming=deepcopy(w.doc)
    incoming.segments[1].text='뒤에서 완성된 발화'
    incoming.segments[1].speaker='A'
    w.apply_partial(incoming);pump(app)
    assert editor(w) is active and active.text()=='작성 중인 교정'
    assert w.table.item(1,3).text()=='뒤에서 완성된 발화'
    assert w.table.item(1,2).text()=='A'
    press(app,w,Qt.Key.Key_Return)
    assert w.doc.segments[0].text=='작성 중인 교정'
    assert editor(w).text()=='뒤에서 완성된 발화'
