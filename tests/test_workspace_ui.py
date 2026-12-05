import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import time
import wave
from copy import deepcopy
import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from yoho.app import MainWindow
from yoho.domain import Transcript,Segment
from yoho.preferences import Preferences
from yoho.workspace import fingerprint


def audio_file(path,value=0):
    path.parent.mkdir(parents=True,exist_ok=True)
    with wave.open(str(path),'wb') as output:
        output.setparams((1,2,16000,0,'NONE','not compressed'))
        output.writeframes(int(value).to_bytes(2,'little',signed=True)*16000*6)
    return path


def wait(app,predicate):
    deadline=time.monotonic()+6
    while not predicate() and time.monotonic()<deadline:
        app.processEvents();QTest.qWait(10)
    assert predicate(),'Timed out waiting for workspace'


@pytest.fixture
def windows(tmp_path):
    app=QApplication.instance() or QApplication([])
    active=[]
    def make():
        w=MainWindow(preferences=Preferences(),workspace_root=tmp_path/'workspace')
        w.errors=[];w.show_error=w.errors.append
        w.show();active.append(w);return w
    yield app,make
    for w in active:
        if not w.workspace.closed:w.close()
    app.processEvents()


def load(app,w,audio):
    assert w.load_path(audio)
    wait(app,lambda:not w.workspace.pending)
    assert not w.errors,w.errors


def fill(w):
    doc=Transcript(w.doc.audio_path,[Segment(0,2,'첫 내용','A'),Segment(2,5,'둘째 내용','B')],
        speaker_mode='fixed',requested_speakers=2,detected_speakers=2)
    w.apply_partial(doc)
    return doc


def test_review_warning_enter_saves_acknowledgement_and_moves_to_next_row(windows, tmp_path):
    from yoho.review_warnings import ENGLISH, SPEAKER, visible_warning

    app, make = windows
    audio = audio_file(tmp_path / 'review.wav')
    window = make()
    load(app, window, audio)
    fill(window)
    first, second = window.doc.segments
    first.review_warnings = {'speaker': SPEAKER, 'text': ENGLISH}
    second.review_warnings = {'text': ENGLISH}
    window.refresh_table()
    assert visible_warning(first, 2) and visible_warning(first, 3)
    window.begin_correction(first.id, 3, play=False)
    editor = window.table.itemDelegate().active_editor
    QTest.keyClick(editor, Qt.Key.Key_Tab)
    wait(app, lambda: window.table.currentColumn() == 4)
    assert visible_warning(first, 2) and visible_warning(first, 3)
    editor = window.table.itemDelegate().active_editor
    QTest.keyClick(editor, Qt.Key.Key_Return)
    wait(app, lambda: window.table.currentRow() == 1)
    assert not visible_warning(first, 2) and not visible_warning(first, 3)
    assert visible_warning(second, 3) == ENGLISH
    assert window.workspace.flush()
    saved, _, _, _ = window.workspace.store.load(window.workspace.path)
    assert not visible_warning(saved.segments[0], 2) and not visible_warning(saved.segments[0], 3)
    assert visible_warning(saved.segments[1], 3) == ENGLISH


def test_enter_edit_and_warning_are_undone_together_with_cursor(windows, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from yoho.review_warnings import ENGLISH, visible_warning

    app, make = windows
    window = make()
    load(app, window, audio_file(tmp_path / 'undo.wav'))
    first = Segment(0, 1, 'Original', 'A', review_warnings={'text': ENGLISH})
    second = Segment(1, 2, 'Next', 'B')
    window.apply_partial(Transcript(window.doc.audio_path, [first, second]))
    first, second = window.doc.segments
    window.begin_correction(first.id, 3)
    delegate = window.table.itemDelegate()
    delegate.active_editor.setText('수정한 대사')
    QTest.keyClick(delegate.active_editor, Qt.Key.Key_Return)
    app.processEvents()
    assert delegate.active_editor.segment_id == second.id
    assert first.text == '수정한 대사' and not visible_warning(first, 3)

    QTest.keyClick(delegate.active_editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    assert delegate.active_editor.segment_id == first.id
    assert first.text == 'Original' and visible_warning(first, 3) == ENGLISH
    QTest.keyClick(delegate.active_editor, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    assert delegate.active_editor.segment_id == second.id
    assert first.text == '수정한 대사' and not visible_warning(first, 3)
    QTest.keyClick(delegate.active_editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    QTest.keyClick(delegate.active_editor, Qt.Key.Key_Return)
    app.processEvents()
    assert first.text == 'Original' and not visible_warning(first, 3)
    QTest.keyClick(delegate.active_editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    assert first.text == 'Original' and visible_warning(first, 3) == ENGLISH


def test_normal_close_restores_edits_cell_cursor_and_paused_audio(windows,tmp_path):
    app,make=windows;audio=audio_file(tmp_path/'audio.wav')
    w=make();load(app,w,audio);fill(w)
    w.table.item(0,3).setText('확정한 수정')
    w.table.item(0,4).setText('(사용자 표현)')
    w.assign_speaker(0,'B')
    w.apply_speaker_names({'B':'내담자'})
    target=w.doc.segments[1].id
    w.begin_correction(target,3)
    editor=w.table.itemDelegate().active_editor
    editor.setText('Enter 전 수정');editor.setCursorPosition(4)
    path=w.workspace.path
    wait(app,lambda:w.player.duration()>0)
    w.player.setPosition(2500)
    assert w.workspace.manual_save()
    doc,view,meta,recovered=w.workspace.store.load(path)
    assert doc.segments[1].text=='둘째 내용' and view['cell']['draft']=='Enter 전 수정'
    assert view['cell']['cursor']==4
    w.close()
    reopened=make();load(app,reopened,audio)
    assert reopened.workspace.list.count()==1 and reopened.workspace.path is None
    assert not reopened.transcribe_btn.isEnabled()
    assert reopened.workspace.resume_path(path)
    wait(app,lambda:reopened.table.itemDelegate().active_editor is not None and not reopened.workspace.suspended)
    restored=reopened.table.itemDelegate().active_editor
    assert restored.segment_id==target and restored.column==3 and restored.text()=='Enter 전 수정'
    assert restored.cursorPosition()==4
    assert reopened.doc.segments[0].text=='확정한 수정' and reopened.doc.segments[0].text_edited
    assert reopened.doc.segments[0].speaker=='B' and reopened.doc.segments[0].speaker_edited
    assert reopened.doc.segments[0].expression_source=='edited'
    assert reopened.doc.speaker_names['B']=='내담자'
    wait(app,lambda:reopened.player.position()==2500)
    assert reopened.player.playbackState()!=reopened.player.PlaybackState.PlayingState


def test_same_audio_renamed_lists_two_jobs_newest_first(windows,tmp_path):
    app,make=windows;audio=audio_file(tmp_path/'audio.wav')
    w=make();load(app,w,audio);fill(w)
    first=w.workspace.path;assert w.save_work()
    assert w.workspace.new_work()
    second=w.workspace.path
    assert first!=second and w.workspace.list.count()==2
    w.close()
    for _ in range(5):app.processEvents();QTest.qWait(20)
    renamed=audio.rename(tmp_path/'renamed.wav')
    reopened=make();load(app,reopened,renamed)
    assert reopened.workspace.list.count()==2
    entries=list(reopened.workspace.items.values())
    listed=[reopened.workspace.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(2)]
    assert listed==[entry['path'] for entry in sorted(entries,key=lambda x:x['saved_ns'],reverse=True)]
    assert reopened.workspace.resume_path(first)
    wait(app,lambda:not reopened.workspace.suspended)
    assert len(reopened.doc.segments)==2 and reopened.doc.audio_path==str(renamed)


def test_same_filename_other_bytes_never_shows_other_audio_jobs(windows,tmp_path):
    app,make=windows
    first=audio_file(tmp_path/'a'/'audio.wav',1)
    other=audio_file(tmp_path/'b'/'audio.wav',2)
    w=make();load(app,w,first);fill(w);assert w.save_work()
    old=w.workspace.path;old_digest=w.workspace.identity.digest
    load(app,w,other)
    assert str(old) not in w.workspace.items
    assert w.workspace.identity.digest!=old_digest
    w.workspace.saved({'path':str(old),'ticket':0,'saved_ns':1,'error':'','summary':{'audio_sha256':old_digest}})
    assert str(old) not in w.workspace.items


def test_escape_removes_saved_uncommitted_draft(windows,tmp_path):
    app,make=windows;w=make();load(app,w,audio_file(tmp_path/'audio.wav'));fill(w)
    w.begin_correction(w.doc.segments[0].id,3)
    editor=w.table.itemDelegate().active_editor;editor.setText('취소할 초안')
    assert w.save_work()
    assert w.workspace.store.load(w.workspace.path)[1]['cell']['draft']=='취소할 초안'
    QTest.keyClick(editor,Qt.Key.Key_Escape)
    wait(app,lambda:w.table.itemDelegate().active_editor is None)
    assert w.workspace.flush()
    view=w.workspace.store.load(w.workspace.path)[1]
    assert not view['cell']['editing'] and 'draft' not in view['cell']
    assert w.doc.segments[0].text=='첫 내용'


def test_internal_work_file_refuses_changed_original_audio(windows,tmp_path):
    app,make=windows;audio=audio_file(tmp_path/'audio.wav',1)
    w=make();load(app,w,audio);fill(w);assert w.save_work()
    path=w.workspace.path;digest=w.workspace.identity.digest;w.close()
    audio_file(audio,2)
    reopened=make();assert reopened.load_path(path)
    wait(app,lambda:not reopened.workspace.pending)
    assert reopened.errors and '다른 파일' in reopened.errors[-1]
    assert reopened.workspace.path is None and not reopened.doc.segments
    assert reopened.workspace.store.inspect(path)['audio_sha256']==digest


def test_interrupted_partial_work_is_restored_without_starting_analysis(windows,tmp_path):
    app,make=windows;audio=audio_file(tmp_path/'audio.wav')
    w=make();load(app,w,audio);doc=fill(w)
    doc=deepcopy(doc);doc.processing_state='transcribing';w.apply_partial(doc)
    w.table.item(0,3).setText('중간 작업 수정')
    path=w.workspace.path;assert w.save_work();w.close()
    reopened=make();load(app,reopened,audio);assert reopened.workspace.resume_path(path)
    wait(app,lambda:not reopened.workspace.suspended)
    assert reopened.doc.processing_state=='cancelled' and reopened.doc.segments[0].text=='중간 작업 수정'
    assert reopened.worker is None


def test_write_failure_is_visible_and_previous_snapshot_is_intact(windows,tmp_path,monkeypatch):
    app,make=windows;w=make();load(app,w,audio_file(tmp_path/'audio.wav'));fill(w);assert w.save_work()
    path=w.workspace.path;before=w.workspace.store.load(path)[0]
    original=w.workspace.store.save
    def fail(*a,**k):raise OSError('disk full')
    monkeypatch.setattr(w.workspace.store,'save',fail)
    w.table.item(0,3).setText('저장 실패할 수정')
    assert not w.save_work()
    assert '저장 실패' in w.workspace.save_status.text() and w.errors
    assert w.workspace.store.load(path)[0]==before
    monkeypatch.setattr(w.workspace.store,'save',original)
    assert w.save_work()


def test_autosave_without_enter_preserves_editor_focus_and_cursor(windows,tmp_path):
    app,make=windows;w=make();load(app,w,audio_file(tmp_path/'audio.wav'));fill(w)
    w.begin_correction(w.doc.segments[1].id,4)
    editor=w.table.itemDelegate().active_editor;editor.setText('(입력 중인 메모)');editor.setCursorPosition(5)
    def persisted():
        view=w.workspace.store.load(w.workspace.path)[1]
        return view.get('cell',{}).get('draft')=='(입력 중인 메모)' and w.workspace.save_status.text().startswith('자동 저장됨')
    wait(app,persisted)
    assert w.table.itemDelegate().active_editor is editor and editor.cursorPosition()==5
    doc,view,meta,recovered=w.workspace.store.load(w.workspace.path)
    assert doc.segments[1].expression=='' and view['cell']['column']==4


def test_input_method_preedit_is_included_in_saved_draft(windows,tmp_path):
    app,make=windows;w=make();load(app,w,audio_file(tmp_path/'audio.wav'));fill(w)
    w.begin_correction(w.doc.segments[0].id,3)
    editor=w.table.itemDelegate().active_editor
    editor.setText('안녕');editor.setCursorPosition(2)
    QApplication.sendEvent(editor,QInputMethodEvent('하',[]))
    assert editor.composing and w.save_work()
    view=w.workspace.store.load(w.workspace.path)[1]
    assert view['cell']['draft']=='안녕하' and view['cell']['cursor']==3
    commit=QInputMethodEvent();commit.setCommitString('하')
    QApplication.sendEvent(editor,commit)


def test_second_window_cannot_overwrite_a_live_work(windows,tmp_path):
    app,make=windows;audio=audio_file(tmp_path/'audio.wav')
    first=make();load(app,first,audio);fill(first);assert first.save_work()
    path=first.workspace.path
    second=make();load(app,second,audio)
    assert not second.workspace.resume_path(path)
    assert second.errors and '다른 YOHO 창' in second.errors[-1]
    assert first.workspace.path==path


def test_ctrl_s_immediately_saves_current_uncommitted_moment(windows,tmp_path):
    import sqlite3,json
    app,make=windows;w=make();load(app,w,audio_file(tmp_path/'audio.wav'));fill(w)
    w.begin_correction(w.doc.segments[1].id,3)
    editor=w.table.itemDelegate().active_editor
    editor.setText('Ctrl+S 순간의 입력');editor.setCursorPosition(6)
    # QAction shortcuts require an active window, even with offscreen QTest keys.
    w.activateWindow();editor.setFocus()
    wait(app,lambda:QApplication.activeWindow() is w and editor.hasFocus())
    QTest.keyClick(editor,Qt.Key.Key_S,Qt.KeyboardModifier.ControlModifier)
    path=w.workspace.path
    # Layout/scroll events may replace the transient status label. Assert the
    # durable manual checkpoint instead: autosave never creates this checkpoint.
    def checkpoint_saved():
        with sqlite3.connect(path) as db:
            row=db.execute('SELECT view FROM checkpoints ORDER BY id DESC LIMIT 1').fetchone()
        if row is None:return False
        cell=json.loads(row[0]).get('cell',{})
        return cell.get('draft')=='Ctrl+S 순간의 입력' and cell.get('cursor')==6
    wait(app,checkpoint_saved)
    doc,view,meta,recovered=w.workspace.store.load(path)
    assert doc.segments[1].text=='둘째 내용' and view['cell']['draft']=='Ctrl+S 순간의 입력'
    assert view['cell']['cursor']==6 and w.table.itemDelegate().active_editor is editor
    editor.setText('그 뒤의 추가 입력')
    w.workspace.save_now();w.workspace.writer.flush()
    with sqlite3.connect(path) as db:
        saved=json.loads(db.execute('SELECT view FROM checkpoints ORDER BY id DESC LIMIT 1').fetchone()[0])
    assert saved['cell']['draft']=='Ctrl+S 순간의 입력'
