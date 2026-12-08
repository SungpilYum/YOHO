"""Frozen-package keyboard/media regression check; invoked only by smoke CLI."""
import time
import json
from PySide6.QtCore import Qt,QEvent
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication
from .domain import Transcript,Segment


def multiline_exercise(window):
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QPlainTextEdit
    app=QApplication.instance();original=window.doc
    size=window.preferences.transcript_font_px;play=window.play_segment
    def pump():
        for _ in range(5):app.processEvents();time.sleep(.01)
    def key(code,mod=Qt.KeyboardModifier.NoModifier):
        QApplication.sendEvent(window.table.itemDelegate().active_editor,QKeyEvent(QEvent.Type.KeyPress,code,mod));pump()
    try:
        window.table.itemDelegate().close_active()
        window.preferences.transcript_font_px=24
        window.play_segment=lambda row:None
        window.doc=Transcript(original.audio_path,[Segment(0,5,'줄바꿈을 확인하는 긴 대화입니다. '*20,'A'),Segment(5,6,'다음 대화','B')])
        window.set_doc();window.begin_correction(window.doc.segments[0].id,3);pump()
        e=window.table.itemDelegate().active_editor
        assert isinstance(e,QPlainTextEdit) and e.document().firstBlock().layout().lineCount()>1
        e.setCursorPosition(0);key(Qt.Key.Key_Down)
        assert e.textCursor().block().layout().lineForTextPosition(e.cursorPosition()).lineNumber()==1
        key(Qt.Key.Key_Up);assert e.cursorPosition()==0
        e.setText('첫 줄');e.moveCursor(QTextCursor.MoveOperation.End)
        key(Qt.Key.Key_Return,Qt.KeyboardModifier.ControlModifier);e.insertPlainText('둘째 줄')
        assert e.text()=='첫 줄\n둘째 줄' and window.table.currentRow()==0
        key(Qt.Key.Key_Return)
        assert window.table.currentRow()==1 and window.doc.segments[0].text=='첫 줄\n둘째 줄'
        return {'word_wrap':True,'visual_up_down':True,'ctrl_enter_newline':True,'enter_next':True}
    finally:
        window.table.itemDelegate().close_active()
        window.preferences.transcript_font_px=size;window.play_segment=play
        window.doc=original;window.set_doc()


def reading_exercise(window):
    """Check chosen scroll location and Ctrl-wheel against the frozen Qt widgets."""
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent
    app=QApplication.instance()
    original=window.doc
    size=window.preferences.transcript_font_px
    play=window.play_segment
    def pump():
        for _ in range(5):app.processEvents();time.sleep(.01)
    def key(code,mod=Qt.KeyboardModifier.NoModifier):
        QApplication.sendEvent(window.table.itemDelegate().active_editor,QKeyEvent(QEvent.Type.KeyPress,code,mod));pump()
    try:
        window.table.itemDelegate().close_active()
        window.play_segment=lambda row:None
        window.doc=Transcript(original.audio_path,[Segment(i,i+1,'테스트 대화 '+str(i),'A' if i%2 else 'B') for i in range(45)])
        window.set_doc();pump()
        window.table.verticalScrollBar().setValue(600);pump()
        window.begin_correction(window.doc.segments[11].id,3);pump()
        y=window.table.rowViewportPosition(11)
        for row in (12,13,14,15):
            key(Qt.Key.Key_Return)
            assert window.table.currentRow()==row and abs(window.table.rowViewportPosition(row)-y)<=1
        key(Qt.Key.Key_Return,Qt.KeyboardModifier.ShiftModifier)
        assert window.table.currentRow()==14 and abs(window.table.rowViewportPosition(14)-y)<=1
        editor=window.table.itemDelegate().active_editor
        editor.setText('저장 전 입력');editor.setCursorPosition(3)
        event=QWheelEvent(QPointF(10,10),QPointF(editor.mapToGlobal(QPoint(10,10))),QPoint(),QPoint(0,120),
            Qt.MouseButton.NoButton,Qt.KeyboardModifier.ControlModifier,Qt.ScrollPhase.NoScrollPhase,False)
        QApplication.sendEvent(editor,event);pump()
        assert window.preferences.transcript_font_px==size+1
        assert editor.text()=='저장 전 입력' and editor.cursorPosition()==3
        assert abs(window.table.rowViewportPosition(14)-y)<=1
        return {'chosen_position_enter':True,'chosen_position_shift_enter':True,'ctrl_wheel_draft_preserved':True}
    finally:
        window.table.itemDelegate().close_active()
        window._zoom_save_timer.stop()
        window.preferences.transcript_font_px=size
        window.play_segment=play
        window.doc=original;window.set_doc()


def exercise(window, audio, report):
    from .review_warnings import visible_warning

    app=QApplication.instance()
    original=window.doc
    window.table.itemDelegate().close_active()
    window.doc=Transcript(str(audio.resolve()),[
        Segment(0,2,'첫 발화','A'),Segment(2,4,'둘째 발화','B'),Segment(4,6,'셋째 발화','A')],
        speaker_mode='fixed',requested_speakers=2,detected_speakers=2)
    window.set_doc()
    window.audio_output.setVolume(0)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
    window.show()
    def editor():return window.table.itemDelegate().active_editor
    def pump():
        for _ in range(3):app.processEvents();time.sleep(.01)
    def wait(predicate):
        deadline=time.monotonic()+5
        while not predicate() and time.monotonic()<deadline:pump()
        assert predicate(),'Keyboard/media transition timed out'
    def key(code,modifiers=Qt.KeyboardModifier.NoModifier):
        widget=editor() or window.table
        QApplication.sendEvent(widget,QKeyEvent(QEvent.Type.KeyPress,code,modifiers))
        QApplication.sendEvent(widget,QKeyEvent(QEvent.Type.KeyRelease,code,modifiers))
        pump()
    try:
        pump()
        window.table.cellDoubleClicked.emit(0,3)
        wait(lambda:editor() is not None and 100<=window.player.position()<2000)
        first = window.doc.segments[0]
        first.review_warnings['speaker'] = '화자 확인'
        editor().setText('키보드로 교정한 내용')
        key(Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier)
        assert window.table.itemDelegate().pending_speaker(first.id) == 'B' and first.speaker == 'A'
        key(Qt.Key.Key_Return)
        wait(lambda:window.table.currentRow()==1 and 2100<=window.player.position()<4000)
        assert first.speaker == 'B' and not visible_warning(first, 2)
        key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert first.speaker == 'A' and first.text == '첫 발화' and visible_warning(first, 2)
        key(Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        assert first.speaker == 'B' and first.text == '키보드로 교정한 내용' and not visible_warning(first, 2)
        position=window.player.position()
        key(Qt.Key.Key_Tab)
        assert editor().column==4 and window.player.position()>=position
        editor().setText('(사용자 관찰)')
        key(Qt.Key.Key_Backtab,Qt.KeyboardModifier.ShiftModifier)
        key(Qt.Key.Key_Backtab,Qt.KeyboardModifier.ShiftModifier)
        assert editor().column==2
        editor().setCurrentIndex(editor().findData('A'))
        key(Qt.Key.Key_Return)
        wait(lambda:window.table.currentRow()==2 and 4100<=window.player.position()<6000)
        key(Qt.Key.Key_Return,Qt.KeyboardModifier.ShiftModifier)
        wait(lambda:window.table.currentRow()==1 and 2100<=window.player.position()<4000)
        assert editor().column==2
        assert window.doc.segments[0].text=='키보드로 교정한 내용'
        assert window.doc.segments[1].speaker=='A' and window.doc.segments[1].speaker_edited
        assert window.doc.segments[1].expression_source=='edited'
        assert not window.table.item(0,3).icon().isNull() and not window.table.item(1,2).icon().isNull()
        project=report.with_suffix('.correction.yoho.json')
        window.doc.save(project)
        assert Transcript.load(project)==window.doc
        assert json.loads(project.read_text(encoding='utf-8'))['version']==5
        return {'double_click_audio':True,'enter_next_audio':True,'shift_enter_previous_audio':True,
            'tab_columns':True,'speaker_edit':True,'dialogue_speaker_shortcut_undo':True,
            'edited_markers':True,'project_version':5}
    finally:
        window.table.itemDelegate().close_active()
        window.player.stop()
        window.doc=original
        window.set_doc()
