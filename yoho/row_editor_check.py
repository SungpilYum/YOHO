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
        rails = []
        for row, segment in enumerate(pane.doc.segments):
            cell = table.visualItemRect(table.item(row, 3))
            color = sample_pixel(image, cell.right() - 5, cell.center().y())
            assert color == transcript_background(segment, pane.preferences, playing=row == pane._playing_row)
            row_colors.append(color.name())
            first = table.visualItemRect(table.item(row, 0))
            rail = sample_pixel(image, first.x() + 2, first.center().y())
            assert rail == QColor(speaker_style(segment.speaker, pane.preferences)[1])
            rails.append(rail.name())
        assert len(set(row_colors)) == 3
        assert len(set(rails)) == 3
        report[theme] = {'speaker_row_colors': row_colors, 'speaker_rails': rails}

        pane.speaker_colors_toggle.click()
        assert not pane.preferences.speaker_colors
        neutral = table.viewport().grab().toImage()
        for row in range(table.rowCount()):
            expected = QColor(theme_color(pane.preferences, 'playing') if row == pane._playing_row else pane.colors['surface'])
            cell = table.visualItemRect(table.item(row, 3))
            first = table.visualItemRect(table.item(row, 0))
            assert sample_pixel(neutral, cell.right() - 5, cell.center().y()) == expected
            assert sample_pixel(neutral, first.x() + 2, first.center().y()) == expected
        pane.speaker_colors_toggle.click()
        assert pane.preferences.speaker_colors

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
    buttons = pane.names_btn.x(), pane.speaker_colors_toggle.x()
    assert pane.names_btn.isVisible() and pane.speaker_colors_toggle.isVisible()
    assert buttons[1] > buttons[0]
    pane.worker, pane.job_panel.kind, pane.live_units = object(), 'convert', 1
    try:
        pane.show_completed_transcript()
        app.processEvents()
        assert pane.status.isHidden()
        assert (pane.names_btn.x(), pane.speaker_colors_toggle.x()) == buttons
    finally:
        pane.worker, pane.job_panel.kind = None, None
        pane.update_transcript_view()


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

        dialog = RowTimeDialog(pane, audio, (0., 4.))
        dialog.output.setVolume(0.)
        dialog.show()
        wait(app, lambda: dialog.player.isSeekable())
        press(dialog.timeline, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        assert dialog.timeline.handles == [1000, 4000]
        press(dialog.timeline, Qt.Key.Key_Return)
        dialog.numbers[1].setValue(2.4)
        press(dialog.timeline, Qt.Key.Key_Space)
        last_stamps = []
        for mark in (1100, 1450, 1750):
            wait(app, lambda: dialog.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
                 and dialog.timeline.playhead >= mark)
            press(dialog.timeline, Qt.Key.Key_T)
            last_stamps.append(dialog.timeline.stamps[-1])
        assert len(set(last_stamps)) == 3 and dialog.timeline.stamps == last_stamps[-2:]
        wait(app, lambda: not dialog.playing and dialog.timeline.playhead == 2400
             and dialog.player.position() == 2400)
        stopped_at = dialog.timeline.playhead
        assert dialog.timeline.handles == [1000, 2400]
        press(dialog.timeline, Qt.Key.Key_Return)
        assert dialog.result_times == (1., 2.4)
        pane.player.pause()

        def select_split():
            modal = next((child for child in pane.findChildren(RowTimeDialog) if child.split and child.isVisible()), None)
            if modal is None:
                return
            modal.timeline.set_handle(0, 3000)
            press(modal.timeline, Qt.Key.Key_Return)

        QTimer.singleShot(10, select_split)
        pane.table.setCurrentCell(1, 3)
        press(pane.table, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        assert [(r.start, r.end) for r in pane.doc.segments[1:3]] == [(2., 3.), (3., 4.)]
        assert pane.doc.segments[1].text == '둘째 발화' and pane.doc.segments[2].text == ''
        assert pane.replay_correction(False)
        pane.update_editor_header()
        assert pane.new_transcription.text() == '새 전사' and pane.new_transcription.isVisible()
        assert pane.new_transcription.width() >= pane.new_transcription.sizeHint().width()
        check_live_speaker_controls(app, pane)
        themes = visual_theme_check(app, shell, pane)
        assert pane.save_work()
        result.update(ok=True, frameless_maximize_restore=True, live_speaker_controls_right=True,
                      enter_playback=True, merge_delete_undo=True, split=True,
                      timeline_stamps_ms=dialog.timeline.stamps, stopped_at_ms=stopped_at,
                      new_transcription_label=pane.new_transcription.text(), themes=themes)
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        shell.close()
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['ok'] else 1
