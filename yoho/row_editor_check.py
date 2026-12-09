"""Exercise transcript editing and audio preview in an isolated installed app."""
import json
import traceback

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication, QScrollArea

from .dialogs import SettingsDialog, SpeakerNamesDialog
from .domain import Segment
from .preferences import Preferences
from .row_time_dialog import RowTimeDialog
from .theme import speaker_style, theme_color, transcript_background
from .workbench import Workbench
from .workspace_check import wait


def press(widget, key, mods=Qt.KeyboardModifier.NoModifier):
    QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, key, mods))


def sample_pixel(image, x, y):
    scale = image.devicePixelRatio()
    return image.pixelColor(round(x * scale), round(y * scale))


def visual_theme_check(app, shell, pane):
    table = pane.table
    report = {}
    for theme in ('dark', 'light', 'dark'):
        shell.set_preview_theme(theme, persist=False)
        table.setCurrentCell(1, 3)
        table.scrollToTop()
        app.processEvents()
        image = table.viewport().grab().toImage()
        row_colors = []
        speaker_inks = []
        for row, segment in enumerate(pane.doc.segments):
            cell = table.visualItemRect(table.item(row, 3))
            color = sample_pixel(image, cell.right() - 5, cell.center().y())
            expected = pane.colors['edit' if table.selectionModel().isRowSelected(row) or row == pane._playing_row else 'surface']
            assert color == QColor(expected)
            row_colors.append(color.name())
            speaker_inks.append(speaker_style(segment.speaker, pane.preferences)[1].lower())
        report[theme] = {'speaker_row_colors': row_colors, 'speaker_inks': speaker_inks}

        dialogs = (RowTimeDialog(pane, None, (0., 4.)), RowTimeDialog(pane, None, (0., 4.), split=True),
                   SpeakerNamesDialog(pane.doc, parent=pane), SettingsDialog(pane.preferences, pane))
        for dialog in dialogs:
            dialog.show()
            app.processEvents()
            if isinstance(dialog, RowTimeDialog):
                for number in dialog.numbers:
                    color = QColor(pane.colors['surface'])
                    field = number.lineEdit()
                    assert sample_pixel(number.grab().toImage(), number.width() - 6, number.height() // 2) == color
                    assert sample_pixel(field.grab().toImage(), field.width() - 5, field.height() // 2) == color
                    report[theme]['time_fields'] = color.name()
            else:
                scroll = dialog.findChild(QScrollArea).viewport()
                color = QColor(pane.colors['window'])
                assert sample_pixel(scroll.grab().toImage(), 3, scroll.height() - 8) == color
                assert sample_pixel(dialog.grab().toImage(), 3, 3) == color
                report[theme][type(dialog).__name__] = color.name()
            dialog.close()
            dialog.deleteLater()
    return report


def check_window_frame(app, shell):
    assert shell.windowFlags() & Qt.WindowType.FramelessWindowHint
    shell.window_chrome.maximize.click()
    wait(app, shell.isMaximized)
    shell.window_chrome.maximize.click()
    wait(app, lambda: not shell.isMaximized())


def check_live_speaker_controls(app, pane):
    app.processEvents()
    position = pane.names_btn.x()
    assert pane.names_btn.isVisible()
    pane.worker, pane.job_panel.kind, pane.live_units = object(), 'convert', 1
    try:
        pane.show_completed_transcript()
        app.processEvents()
        assert pane.status.isHidden()
        assert pane.names_btn.x() == position
    finally:
        pane.worker, pane.job_panel.kind = None, None
        pane.update_transcript_view()


def check_ink_editor(app, pane):
    from .revisions import edit
    from .transcription_state import artwork

    assert all(not artwork(mode).isNull() for mode in ('light', 'dark'))
    assert artwork('light').toImage() != artwork('dark').toImage()
    rows = [Segment(i, i+1, text, speaker) for i, (speaker, text) in enumerate((
        ('A', '첫 대화'), ('A', '원문'), ('B', '다음'), ('B', '대화'),
        ('B', '확인할 대사'), ('미지정', '하나'), ('미지정', '둘')))]
    rows[0].expression = '웃음'
    rows[4].review_warnings['speaker'] = '확인 필요'
    edit(rows[1], 'text', '고친 대화')
    pane.doc.segments = rows.copy()
    pane.refresh_table()
    menu = pane.names_btn.menu()
    assert pane.names_btn.text() == '화자 편집'
    assert [action.text() for action in menu.actions()] == ['화자 이름 지정…', '같은 화자의 연속 행 합치기…']

    def name_first_speaker():
        dialog = QApplication.activeModalWidget()
        dialog.edits['A'].setText('상담자')
        dialog.accept()

    QTimer.singleShot(0, name_first_speaker)
    menu.actions()[0].trigger()
    pane.update_editor_header()
    assert not pane.speaker_controls.isVisible()
    pane.table.setCurrentCell(1, 3)
    assert '상담자' in pane.table.item(0, 2).text()

    confirm = pane.confirm_turn_merge
    try:
        pane.confirm_turn_merge = lambda before, after, runs: (before, after, runs) == (7, 5, 2)
        pane.merge_turns_action.trigger()
    finally:
        pane.confirm_turn_merge = confirm
    merged = pane.doc.segments
    assert len(merged) == 5 and merged[0].text == '첫 대화 고친 대화'
    assert merged[0].versions['text']['ai'] == '첫 대화 원문' and not merged[1].text_edited
    assert (merged[0].start, merged[0].end) == (0, 2)
    assert merged[2].review_warnings and merged[-1].speaker == '미지정'
    assert pane.workspace.flush()
    saved = pane.workspace.store.load(pane.workspace.path)[0]
    assert '첫 대화 (웃음) 고친 대화' in saved.counseling_text()
    press(pane.table, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert [row.id for row in pane.doc.segments] == [row.id for row in rows]
    assert pane.table.currentRow() == 1

    row = pane.doc.segments[0]
    delegate = pane.table.itemDelegate()
    heights = []
    for count in (1, 2, 3):
        row.text = '\n'.join(['한 줄의 대화'] * count)
        pane.refresh_table()
        heights.append(pane.table.rowHeight(0))
    assert heights[0] < heights[1] < heights[2], heights
    row.text = '자동 줄바꿈을 확인하는 대화입니다. ' * 20
    pane.refresh_table()
    assert pane.table.rowHeight(0) > heights[0]
    pane.begin_correction(row.id, 3)
    editor = delegate.active_editor
    editor.setText('대화를 수정하면서 여러 줄을 확인합니다. ' * 30)
    app.processEvents()
    assert pane.table.rowHeight(0) > heights[2]
    editor.setText('짧게')
    app.processEvents()
    assert pane.table.rowHeight(0) < heights[2]
    delegate.commit_active()
    delegate.close_active()
    return heights


def run_window_frame(audio, root, report):
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    shell = Workbench(preferences=Preferences(), workspace_root=root, preview=True)
    shell.show()
    result = {'ok': False}
    try:
        check_window_frame(app, shell)
        assert shell.open_source(audio)
        pane = shell.active
        errors = []
        pane.show_error = errors.append
        wait(app, lambda: pane.workspace.path is not None or bool(errors))
        assert not errors, errors
        pane.doc.segments = [Segment(0, 2, '첫 발화', 'A'), Segment(2, 4, '둘째 발화', 'B')]
        pane.refresh_table()
        check_live_speaker_controls(app, pane)
        result.update(ok=True, frameless_maximize_restore=True, live_speaker_controls_right=True)
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        shell.close()
    return 0 if result['ok'] else 1


def run(audio, root, report):
    class SmokePreferences(Preferences):
        @staticmethod
        def path():
            return root / 'preferences.json'

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    shell = Workbench(preferences=SmokePreferences(), workspace_root=root)
    shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    shell.show()
    result = {'ok': False}
    try:
        check_window_frame(app, shell)
        assert shell.open_source(audio)
        pane = shell.active
        wait(app, lambda: pane.workspace.path is not None and pane.player.duration() >= 6000)
        pane.audio_output.setVolume(0.)
        pane.doc.segments = [Segment(0, 2, '첫 발화', 'A'), Segment(2, 4, '둘째 발화', 'B'),
                             Segment(4, 6, '셋째 발화', '미지정')]
        pane.doc.segments[1].review_warnings['speaker'] = '임시 배정'
        pane.refresh_table()
        ids = [row.id for row in pane.doc.segments]
        delegate = pane.table.itemDelegate()
        pane.begin_correction(ids[0], 3, play=True)
        press(delegate.active_editor, Qt.Key.Key_Return)
        wait(app, lambda: delegate.active_editor is not None and delegate.active_editor.segment_id == ids[1])
        assert pane.segment_end == 4000
        press(delegate.active_editor, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        assert len(pane.doc.segments) == 2 and pane.doc.segments[0].text == '첫 발화 둘째 발화'
        press(pane.table, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert [r.id for r in pane.doc.segments] == ids
        assert pane.doc.segments[1].review_warnings['speaker'] == '임시 배정'
        pane.begin_correction(ids[1], 3)
        press(delegate.active_editor, Qt.Key.Key_Delete,
              Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        assert delegate.active_editor.segment_id == ids[2] and pane.segment_end == 6000
        press(delegate.active_editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert [r.id for r in pane.doc.segments] == ids

        pane.begin_correction(ids[1], 3)
        press(delegate.active_editor, Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier)
        new = pane.doc.segments[1]
        assert (new.start, new.end, new.speaker, new.text) == (0, 2, '미지정', '')
        assert pane.segment_end == 2000 and delegate.active_editor.segment_id == new.id
        press(delegate.active_editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert [r.id for r in pane.doc.segments] == ids
        assert pane.table.horizontalHeader().visualIndex(0) == 4 and pane.table.isColumnHidden(1)
        assert pane.table.item(1, 0).text() == '0:02'
        assert pane.doc.audio_duration and pane.session_duration.text().startswith('전체 상담 시간')
        pane.update_editor_header()
        assert pane.new_transcription.text() == '새 전사' and pane.new_transcription.isVisible()
        assert pane.new_transcription.width() >= pane.new_transcription.sizeHint().width()
        check_live_speaker_controls(app, pane)
        themes = visual_theme_check(app, shell, pane)
        wrap_heights = check_ink_editor(app, pane)
        assert pane.save_work()
        result.update(ok=True, frameless_maximize_restore=True, live_speaker_controls_right=True,
                      enter_playback=True, merge_delete_undo=True, inherited_playback_undo=True,
                      duration_seconds=pane.doc.audio_duration,
                      new_transcription_label=pane.new_transcription.text(), themes=themes,
                      batch_merge_save_undo=True, wrapped_row_heights=wrap_heights, themed_waveform=True)
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        shell.close()
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['ok'] else 1

def run_silence_review(project, root, report):
    """Play saved gaps through the same Enter navigation and multimedia backend as the editor."""
    from pathlib import Path
    from .domain import Transcript
    from .workspace import fingerprint
    from PySide6.QtMultimedia import QAudioBufferOutput

    class LocalPreferences(Preferences):
        @staticmethod
        def path():
            return root / 'preferences.json'

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    shell = Workbench(preferences=LocalPreferences(), workspace_root=root, preview=True)
    shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    shell.show()
    result = {'ok': False, 'played': []}
    try:
        doc = Transcript.load(project)
        audio = Path(doc.audio_path)
        work, _ = shell.store.create(fingerprint(audio), audio, doc)
        assert shell.open_source(work)
        pane = shell.active
        wait(app, lambda: pane.workspace.path is not None and pane.player.duration() > 0 and
             len(pane.doc.segments) == len(doc.segments))
        assert pane.player.source().toLocalFile() and Path(pane.player.source().toLocalFile()).samefile(audio)
        result['saved_project'] = str(work)
        pane.audio_output.setVolume(0.)
        tap = QAudioBufferOutput(pane.player)
        buffers = []
        tap.audioBufferReceived.connect(lambda buf: buffers.append(buf.frameCount()) if buf.isValid() else None)
        pane.player.setAudioBufferOutput(tap)
        delegate = pane.table.itemDelegate()
        for i, row in enumerate(doc.segments):
            if row.speaker or i == 0:
                continue
            pane.begin_correction(doc.segments[i-1].id, 3)
            wait(app, lambda: delegate.active_editor is not None and delegate.active_editor.segment_id == doc.segments[i-1].id)
            buffers.clear()
            press(delegate.active_editor, Qt.Key.Key_Return)
            wait(app, lambda: pane._playing_row == i and delegate.active_editor is not None and
                 delegate.active_editor.segment_id == row.id and buffers and
                 row.start*1000+40 <= pane.player.position() < row.end*1000)
            assert pane.segment_end == round(row.end*1000)
            assert pane.table.item(i, 2).text() == ''
            result['played'].append([row.start, row.end, row.text, pane.player.position()])
            press(delegate.active_editor, Qt.Key.Key_Return)
            wait(app, lambda: pane._playing_row == i+1 and delegate.active_editor is not None and
                 delegate.active_editor.segment_id == doc.segments[i+1].id)
            delegate.close_active()
        assert result['played']
        result['ok'] = True
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        shell.close()
    return 0 if result['ok'] else 1
