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


def test_speaker_numbers_commit_with_enter_and_advance(window):
    app, w, played = window
    w.table.setCurrentCell(0, 2)
    w.table.setFocus()
    press(app, w, Qt.Key.Key_2)
    assert editor(w).currentData() == 'B' and w.doc.segments[0].speaker == 'A'
    press(app, w, Qt.Key.Key_Return)
    assert w.doc.segments[0].speaker == 'B' and w.doc.segments[0].speaker_edited
    assert (w.table.currentRow(), w.table.currentColumn()) == (1, 2) and played == [1]
    press(app, w, Qt.Key.Key_1)
    press(app, w, Qt.Key.Key_Return)
    assert w.doc.segments[1].speaker == 'A' and w.table.currentRow() == 2
    press(app, w, Qt.Key.Key_1)
    press(app, w, Qt.Key.Key_0, Qt.KeyboardModifier.KeypadModifier)
    assert editor(w).currentData() == 'J'
    press(app, w, Qt.Key.Key_Return)
    assert w.doc.segments[2].speaker == 'J'


def test_choose_speaker_from_dialogue_and_undo_the_entire_correction(window):
    from yoho.review_warnings import visible_warning

    app, w, played = window
    row = w.doc.segments[0]
    row.review_warnings = {'speaker': '화자 확인', 'text': '대화 확인'}
    w.begin_correction(row.id, 3, play=True)
    app.processEvents()
    active = editor(w)
    active.setText('대화 수정')
    active.setCursorPosition(2)
    press(app, w, Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier)
    assert editor(w) is active and active.cursorPosition() == 2 and played == [0]
    assert w.table.itemDelegate().pending_speaker(row.id) == 'B' and row.speaker == 'A'
    press(app, w, Qt.Key.Key_Return)
    assert (row.text, row.speaker, row.speaker_edited) == ('대화 수정', 'B', True)
    assert not visible_warning(row, 2) and not visible_warning(row, 3)
    assert (w.table.currentRow(), w.table.currentColumn()) == (1, 3) and played == [0, 1]
    assert len(w._correction_undo) == 1

    press(app, w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert (row.text, row.speaker, row.speaker_edited) == ('첫 발화', 'A', False)
    assert visible_warning(row, 2) and visible_warning(row, 3)
    assert (w.table.currentRow(), w.table.currentColumn()) == (0, 3)
    press(app, w, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert (row.text, row.speaker, row.speaker_edited) == ('대화 수정', 'B', True)


def test_dialogue_shortcut_creates_no_new_speaker_and_escape_cancels(window):
    app, w, played = window
    row = w.doc.segments[-1]
    w.table.setCurrentCell(2, 3)
    w.table.setFocus()
    press(app, w, Qt.Key.Key_9, Qt.KeyboardModifier.ControlModifier)
    assert w.table.itemDelegate().pending_speaker(row.id) is None
    press(app, w, Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier)
    assert isinstance(editor(w), QPlainTextEdit) and w.table.itemDelegate().pending_speaker(row.id) == 'B'
    press(app, w, Qt.Key.Key_Escape)
    assert row.speaker == 'A' and w.table.itemDelegate().pending_speaker(row.id) is None
    assert not played and not w._correction_undo


def test_row_menu_add_merge_and_delete_are_undoable(window, monkeypatch):
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    app, w, _ = window
    original = deepcopy(w.doc.segments)

    def trigger(row, choice):
        menu = w.transcript_row_menu(row)
        next(action for action in menu.actions() if action.text() == choice).trigger()
        menu.deleteLater()
        pump(app)

    trigger(0, '아래에 행 추가')
    inserted = w.doc.segments[1]
    assert (inserted.start, inserted.end, inserted.text) == (0, 2, '')
    assert w.replay_correction(False) and w.doc.segments == original
    trigger(0, '아래 행과 병합')
    merged = w.doc.segments[0]
    assert (merged.id, merged.start, merged.end, merged.speaker) == (original[0].id, 0, 4, '미지정')
    assert merged.text == '첫 발화 둘째 발화' and merged.text_edited
    trigger(0, '이 행 삭제')
    assert [row.id for row in w.doc.segments] == [original[-1].id]
    assert w.replay_correction(False) and w.doc.segments[0] == merged
    assert w.replay_correction(False) and w.doc.segments == original
    assert w.replay_correction(True) and len(w.doc.segments) == 2
    assert w.replay_correction(False)
    trigger(0, '위에 행 추가')
    assert w.doc.segments[0].id != original[0].id and w.doc.segments[0].text == ''
    assert w.replay_correction(False)
    w.table.setRangeSelected(QTableWidgetSelectionRange(0, 0, 2, 4), True)
    trigger(1, '선택한 행 병합')
    assert len(w.doc.segments) == 1 and w.doc.segments[0].text == '첫 발화 둘째 발화 셋째 발화'


def test_selected_delete_restores_all_rows_and_same_speaker_merge(window):
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    _, w, _ = window
    w.doc.segments[1].speaker = 'A'
    original = deepcopy(w.doc.segments)
    w.table.setRangeSelected(QTableWidgetSelectionRange(0, 0, 1, 4), True)
    menu = w.transcript_row_menu(1)
    next(action for action in menu.actions() if action.text() == '선택한 행 삭제').trigger()
    assert w.doc.segments == original[2:]
    assert w.replay_correction(False) and w.doc.segments == original
    assert w.perform_row_action('merge_above', 1)
    assert w.doc.segments[0].speaker == 'A'
    assert w.replay_correction(False) and w.doc.segments == original


def test_enter_row_shortcuts_and_undo(window):
    app, w, played = window
    ids = [row.id for row in w.doc.segments]
    w.doc.segments[1].review_warnings['speaker'] = '임시 배정'
    w.begin_correction(ids[0], 3, play=True)
    press(app, w, Qt.Key.Key_Return)
    assert played == [0, 1]
    press(app, w, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
    assert len(w.doc.segments) == 2 and w.table.currentColumn() == 3
    assert w.doc.segments[0].text == '첫 발화 둘째 발화'
    press(app, w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert [row.id for row in w.doc.segments] == ids
    assert w.doc.segments[1].review_warnings['speaker'] == '임시 배정'
    w.begin_correction(ids[1], 3)
    press(app, w, Qt.Key.Key_Delete, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert len(w.doc.segments) == 2 and editor(w).segment_id == ids[2] and played[-1] == 1
    press(app, w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert [row.id for row in w.doc.segments] == ids
    w.begin_correction(ids[0], 3)
    QApplication.sendEvent(editor(w), QInputMethodEvent('한', []))
    press(app, w, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
    assert len(w.doc.segments) == 3 and editor(w).composing
    QApplication.sendEvent(editor(w), QInputMethodEvent('', []))
    press(app, w, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
    assert len(w.doc.segments) == 2 and w.doc.segments[0].id == ids[0]
    press(app, w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert [r.id for r in w.doc.segments] == ids


def test_editing_menu_has_native_and_row_actions_without_committing(window):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtWidgets import QMenu

    app, w, _ = window
    w.begin_correction(w.doc.segments[1].id, 3)
    current = editor(w)
    current.setText('선택한 글자')
    current.setSelection(0, 3)
    decorate = current.row_menu_callback
    opened = []

    def inspect_menu(menu):
        decorate(menu)
        opened.append(any(action.text() == '행 편집' and action.menu() for action in menu.actions()))
        QTimer.singleShot(10, menu, menu.close)

    current.row_menu_callback = inspect_menu
    point = current.viewport().rect().center()
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, current.viewport().mapToGlobal(point))
    QApplication.sendEvent(current.viewport(), event)
    assert opened == [True] and current.selectedText() == '선택한'
    assert editor(w) is current and w.doc.segments[1].text == '둘째 발화'
    current.row_menu_callback = decorate
    menu = current.createStandardContextMenu()
    current.row_menu_callback(menu)
    submenu = next(a.menu() for a in menu.actions() if a.text() == '행 편집')
    entries = {a.text(): a for a in submenu.actions()}
    assert len(menu.actions()) > 4 and any(isinstance(a.menu(), QMenu) for a in menu.actions())
    assert not entries['위 행과 병합'].icon().isNull()
    assert entries['위 행과 병합'].shortcut().toString() == 'Alt+Up'
    assert current.selectedText() == '선택한' and w.doc.segments[1].text == '둘째 발화'
    entries['위 행과 병합'].trigger()
    pump(app)
    assert w.doc.segments[0].text == '첫 발화 선택한 글자'


def test_insert_shortcuts_copy_audio_focus_and_restore(window):
    app, w, played = window
    original = deepcopy(w.doc.segments)
    original[0].start = w.doc.segments[0].start = .315
    alt_shift = Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier
    for key, index, src in ((Qt.Key.Key_Up, 1, 0), (Qt.Key.Key_Down, 2, 1)):
        w.begin_correction(original[1].id, 3)
        press(app, w, key, alt_shift)
        new = w.doc.segments[index]
        assert (new.start, new.end) == (original[src].start, original[src].end)
        assert (new.text, new.speaker) == ('', '미지정')
        assert played[-1] == index and editor(w).segment_id == new.id
        press(app, w, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert w.doc.segments == original
    assert not w.perform_row_action('split', 1)
    assert [a.text() for a in w.transcript_row_menu(1).actions()].count('이 행 분할') == 0
    assert w.table.isColumnHidden(1) and w.table.horizontalHeader().visualIndex(0) == 4
    assert w.table.item(0, 0).text() == '0:00'


def test_speaker_ink_changes_and_row_paper_stays_neutral_in_both_themes(window):
    from yoho.theme import speaker_style, transcript_background

    app, w, _ = window
    first, second, third = w.doc.segments
    third.speaker = '미지정'
    for theme in ('light', 'dark'):
        w.preferences.theme = theme
        w.refresh_table()
        colors = [transcript_background(row, w.preferences) for row in (first, second, third)]
        assert len({color.name() for color in colors}) == 1
        inks = [speaker_style(row.speaker, w.preferences)[1] for row in (first, second, third)]
        assert len(set(inks)) == 3
        image = w.table.viewport().grab().toImage()
        scale = image.devicePixelRatio()
        for index, expected in enumerate(colors):
            rect = w.table.visualItemRect(w.table.item(index, 0))
            assert image.pixelColor(round((rect.x() + 7) * scale), round(rect.center().y() * scale)) == expected
        w.assign_speaker(1, 'A')
        assert transcript_background(second, w.preferences) == colors[0]
        assert speaker_style(second.speaker, w.preferences)[1] == inks[0]
        w.assign_speaker(1, 'B', allow_new=True)


def test_time_dialog_keyboard_and_split_preserve_text(window, monkeypatch):
    from yoho.row_time_dialog import RowTimeDialog
    from yoho.revisions import edit

    app, w, _ = window
    dialog = RowTimeDialog(w, None, (0, 4))
    dialog.show()
    pump(app)
    QTest.keyClick(dialog.timeline, Qt.Key.Key_Right)
    QTest.keyClick(dialog.timeline, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(dialog.timeline, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert dialog.timeline.handles == [1110, 4000]
    QTest.keyClick(dialog.timeline, Qt.Key.Key_Return)
    assert dialog.active == 1 and dialog.timeline.hasFocus()
    QTest.keyClick(dialog.timeline, Qt.Key.Key_Left)
    assert dialog.timeline.handles == [1110, 3900]
    QTest.keyClick(dialog.timeline, Qt.Key.Key_Return)
    assert dialog.result_times == (1.11, 3.9)
def test_range_handles_never_move_each_other_and_stamps_are_bounded(window):
    from yoho.row_time_dialog import RowTimeDialog

    app,w,_ = window
    dialog = RowTimeDialog(w, None, (1., 5.))
    dialog.show()
    pump(app)
    timeline = dialog.timeline
    y = timeline.track_y
    drag = Qt.MouseButton.LeftButton
    def point(ms): return QPoint(round(timeline.x_at(ms)), y)
    QTest.mousePress(timeline, drag, pos=point(5000))
    QTest.mouseMove(timeline, point(3600))
    QTest.mouseRelease(timeline, drag, pos=point(3600))
    ending = timeline.handles[1]
    assert abs(ending - 3600) < 20 and timeline.handles[0] == 1000
    QTest.mousePress(timeline, drag, pos=point(1000))
    QTest.mouseMove(timeline, point(4500))
    QTest.mouseRelease(timeline, drag, pos=point(4500))
    assert timeline.handles == [ending - 1, ending]
    dialog.numbers[0].setValue(1.5)
    assert timeline.handles == [1500, ending]
    for stamp in (1900, 2400, 2600):
        timeline.add_stamp(stamp)
    assert timeline.stamps == [2400, 2600]
    timeline.set_playhead(2000)
    assert timeline.playhead == 2000 and timeline.stamps == [2400, 2600]
    dialog.reject()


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
