from datetime import datetime
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QFontInfo, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLabel, QMessageBox, QTabBar, QToolButton

from yoho.workbench_navigation import ROLE, WORK_MIME
from run_yoho_ui_preview import PreviewPreferences, PreviewWindow, WorkPane, sample_recording
from yoho.dialogs import ExportDialog
from yoho.workbench_theme import FONT_FAMILY
from yoho.workspace_check import wait


@pytest.fixture(autouse=True)
def report_unexpected_preview_dialogs(monkeypatch):
    errors = []
    monkeypatch.setattr(WorkPane, "show_error", lambda _pane, message: errors.append(message))
    yield
    assert not errors, errors


def make_preview(root):
    app = QApplication.instance() or QApplication([])
    window = PreviewWindow(root, PreviewPreferences())
    window.show()
    app.processEvents()
    return app, window


def activate(app, widget, item):
    widget.setCurrentItem(item)
    widget.setFocus()
    QTest.keyClick(widget, Qt.Key.Key_Return)
    app.processEvents()


def test_dialogue_font_only_changes_dialogue_and_survives_settings(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QStyleOptionViewItem
    from yoho.dialogs import SettingsDialog

    monkeypatch.setattr(PreviewPreferences, 'path', staticmethod(lambda: tmp_path / 'prefs.json'))
    app, preview = make_preview(tmp_path)
    try:
        sample = next(path for path, meta in preview.all_works() if meta.get('preview_session') == 3)
        assert preview.open_saved(sample)
        pane = preview.active
        wait(app, lambda: pane.doc is not None and pane.doc.segments)
        delegate = pane.table.itemDelegate()
        def family_at(column):
            opt = QStyleOptionViewItem()
            opt.initFrom(pane.table)
            delegate.initStyleOption(opt, pane.table.model().index(0, column))
            return opt.font.family()

        before = [family_at(c) for c in range(5)]
        selector = preview.dialogue_font_selector
        choices = [i for i in range(selector.count()) if selector.itemData(i) and selector.itemData(i) != before[3]]
        if not choices:
            pytest.skip("A second installed font is required")
        selector.setCurrentIndex(choices[0])
        selected = selector.currentData()
        assert [family_at(c) for c in range(5)] == before[:3] + [selected, before[4]]
        assert PreviewPreferences.load().dialogue_font == selected
        assert SettingsDialog(preview.preferences, preview).value().dialogue_font == selected
        pane.begin_correction(pane.doc.segments[0].id, 3)
        wait(app, lambda: delegate.editing_cell() == (0, 3))
        assert delegate.active_editor.font().family() == selected
        QTest.keyClick(delegate.active_editor, Qt.Key.Key_Escape)
        selector.setCurrentIndex(0)
        assert family_at(3) == before[3]
    finally:
        preview.close()

def test_editor_title_is_saved_with_the_work(tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPreferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    app, preview = make_preview(tmp_path)
    try:
        audio = tmp_path / 'source.wav'
        sample_recording(audio, 620)
        assert preview.load_path(audio)
        pane = preview.active
        wait(app, lambda: pane.workspace.path is not None)
        path = pane.workspace.path
        title = pane.title_editor

        QTest.mouseDClick(pane.editor_heading, Qt.MouseButton.LeftButton)
        assert title.input.isVisible() and title.input.text() == audio.stem
        title.input.setText('첫 상담 기록')
        QTest.keyClick(title.input, Qt.Key.Key_Return)
        assert preview.store.inspect(path)['title'] == '첫 상담 기록'
        assert pane.editor_heading.text() == preview.tabs.tabText(preview.tab_index(pane)) == '첫 상담 기록'

        QTest.mouseDClick(pane.editor_heading, Qt.MouseButton.LeftButton)
        title.input.setText('취소할 변경')
        QTest.keyClick(title.input, Qt.Key.Key_Escape)
        assert preview.store.inspect(path)['title'] == '첫 상담 기록'

        QTest.mouseDClick(pane.editor_heading, Qt.MouseButton.LeftButton)
        title.input.setText('두 번째 제목')
        QTest.mouseClick(pane.workspace.save_button, Qt.MouseButton.LeftButton)
        assert preview.close_tab(preview.tab_index(pane))
        assert preview.open_saved(path)
        assert preview.active.editor_heading.text() == '두 번째 제목'
        assert preview.store.inspect(path)['audio_name'] == audio.name
        preview.show_page('clients')
        entries = {preview.unclassified_tree.topLevelItem(i).data(0, ROLE + 1):
                   preview.unclassified_tree.topLevelItem(i).text(0)
                   for i in range(preview.unclassified_tree.topLevelItemCount())}
        assert entries.get(str(path)) == '두 번째 제목.yoho', entries
    finally:
        preview.close()


def test_transcription_controls_follow_work_state(tmp_path, monkeypatch):
    from yoho.app import MainWindow
    from yoho.whisper_backend import WPE_PRESET

    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    try:
        audio = tmp_path / "new.wav"
        sample_recording(audio, 620)
        assert preview.load_path(audio)
        pane = preview.active
        wait(app, lambda: pane.workspace.path is not None)
        assert pane.speaker_controls.isVisible()
        assert not pane.workspace.new_button.isVisible()
        assert pane.model_choices.isVisible() and pane.start_transcription_button.isVisible()
        assert not pane.new_transcription.isVisible() and not pane.resume_transcription_button.isVisible()
        assert not pane.transcribe_btn.isVisible() and pane.progress_box.isHidden()
        assert QFontInfo(pane.editor_heading.font()).family() == FONT_FAMILY
        calls = []
        monkeypatch.setattr(MainWindow, 'start_transcription', lambda current, *, engine_key: calls.append((engine_key, current.speaker_mode.currentData(), current.speaker_count.value())))
        monkeypatch.setattr(MainWindow, 'resume_transcription',
                            lambda current, *, confirm_model_change: calls.append((
                                current.doc.resume_data['signature']['engine'], confirm_model_change)))
        pane.wpe_choice.click()
        stepper = pane.speaker_stepper
        assert stepper.entry.isVisible() and pane.speaker_auto.isVisible()
        assert not pane.speaker_count.isVisible() and not stepper.plus.icon().isNull()
        assert pane.speaker_count.value() == 2 and not pane.speaker_auto.isChecked()
        for width in (930, 1280):
            preview.resize(width, 700)
            app.processEvents()
            def bounds(widget):
                return widget.rect().translated(widget.mapTo(pane.model_choices, QPoint(0, 0)))

            heading, start = bounds(pane.model_heading), bounds(pane.start_transcription_button)
            moss, wpe, speakers = map(bounds, (pane.moss_choice, pane.wpe_choice, pane.speaker_controls))
            assert heading.left() == moss.left()
            assert start.right() == speakers.right()
            assert abs(heading.center().y() - start.center().y()) <= 1
            assert abs(moss.center().y() - speakers.center().y()) <= 1
            assert start.bottom() < speakers.top() and wpe.right() < speakers.left()
            caption, count, auto = map(bounds, (pane.speaker_count_label, stepper, pane.speaker_auto))
            assert count.left() - caption.right() == auto.left() - count.right() == 5
        QTest.mouseClick(stepper.plus, Qt.MouseButton.LeftButton)
        assert pane.speaker_count.value() == 3
        pane.speaker_auto.click()
        assert not stepper.entry.isEnabled() and not stepper.plus.isEnabled()
        pane.start_transcription_button.click()
        assert calls[-1][:2] == (WPE_PRESET, "auto")
        pane.speaker_auto.click()
        QTest.keyClick(stepper.entry, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(stepper.entry, "4")
        pane.start_transcription_button.click()
        assert calls[-1] == (WPE_PRESET, "hint", 4)

        pane.doc.resume_data = {"signature": {"engine": WPE_PRESET, "format": 2}, "complete": False,
                                "windows": [[0, 20], [20, 40]], "completed": [0]}
        pane.update_editor_header()
        assert not pane.model_choices.isVisible()
        assert pane.resume_transcription_button.isVisible() and pane.new_transcription.isVisible()
        assert not pane.speaker_controls.isVisible()
        assert pane.resume_model.isVisible() and 'Whisper Turbo' in pane.resume_model.text()
        pane.resume_transcription_button.click()
        assert calls[-1] == (WPE_PRESET, False)

        pane.doc.resume_data.update(complete=True, parallel_speaker_report={'silhouette': 0.5})
        pane.update_editor_header()
        pane.preferences.developer_mode = True
        pane.update_transcription_actions()
        assert not pane.speaker_controls.isVisible()
        assert not hasattr(pane, 'transcription_menu')

        completed = next(path for path, meta in preview.all_works() if meta.get("preview_session") == 3)
        assert preview.open_saved(completed)
        pane = preview.active
        wait(app, lambda: pane.connected)
        assert not pane.model_choices.isVisible() and pane.new_transcription.isVisible()
        assert pane.new_transcription.text() == '새 전사'
        assert pane.new_transcription.width() >= pane.new_transcription.sizeHint().width()
        assert not pane.resume_transcription_button.isVisible() and pane.progress_box.isHidden()
        original = pane.workspace.path
        count = preview.tabs.count()
        pane.new_transcription.click()
        fresh = preview.active
        wait(app, lambda: fresh.workspace.path is not None)
        assert fresh is not pane and preview.tabs.count() == count + 1
        assert fresh.workspace.path != original and not fresh.doc.segments and fresh.model_choices.isVisible()
        assert pane.workspace.path == original and pane.doc.segments
        assert preview.store.load(original)[0].segments
        preview.resize(930, 700)
        app.processEvents()
        for index in range(preview.tabs.count()):
            tab_box = preview.tabs.tabRect(index)
            slot = preview.tabs.tabButton(index, QTabBar.ButtonPosition.RightSide)
            close = slot.findChild(QToolButton, "tabClose")
            edge = close.mapTo(preview.tabs, close.rect().bottomRight())
            assert tab_box.right() - edge.x() >= 8
    finally:
        preview.close()
        app.processEvents()


def test_rounded_transcript_and_hidden_column_shades(tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    try:
        path = next(path for path, meta in preview.all_works() if meta.get("preview_session") == 3)
        assert preview.open_saved(path)
        pane = preview.active
        wait(app, lambda: pane.connected)
        table = pane.table
        for theme in ("light", "dark"):
            preview.set_preview_theme(theme, persist=False)
            table.columns.set_collapsed(0, True)
            table.columns.set_collapsed(4, True)
            app.processEvents()
            frame = pane.transcript_frame.grab().toImage()
            ratio = frame.devicePixelRatio()
            right = int(pane.transcript_frame.width() * ratio) - 1
            bottom = int(pane.transcript_frame.height() * ratio) - 1
            page, stroke = (QColor(pane.colors[key]) for key in ("window", "tableBorder"))
            assert table.mask().isEmpty()
            assert pane.transcript_frame.outline.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            assert all(frame.pixelColor(x, y) == page for x, y in ((0, 0), (right, 0), (0, bottom), (right, bottom)))
            assert all(frame.pixelColor(x, y) == stroke for x, y in (
                (right // 2, 0), (right // 2, bottom), (0, bottom // 2), (right, bottom // 2)))
            # The rounded stroke should be visible between the page and the
            # shaded first header where the old mask exposed a hard step.
            corner = round(4 * ratio)
            assert frame.pixelColor(corner, corner) not in (page, QColor(pane.colors["hiddenColumnHeader"]))
            header = table.horizontalHeader()
            x = header.sectionViewportPosition(0) + header.sectionSize(0) // 2
            header_image = header.viewport().grab().toImage()
            body_image = table.viewport().grab().toImage()
            assert header_image.pixelColor(x, header.height() // 2) == QColor(pane.colors["hiddenColumnHeader"])
            assert body_image.pixelColor(x, 14) == QColor(pane.colors["hiddenColumn"])
            table.columns.create_menu(0).actions()[0].trigger()
            table.columns.create_menu(4).actions()[0].trigger()
            assert not table.columns.is_collapsed(0)
            assert table.horizontalHeaderItem(0).text() == "시각"
    finally:
        preview.close()
        app.processEvents()


def test_workbench_keeps_row_and_dialog_backgrounds_in_sync(tmp_path, monkeypatch):
    from yoho.domain import Segment
    from yoho.row_editor_check import visual_theme_check

    monkeypatch.setattr(PreviewPreferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    app, preview = make_preview(tmp_path)
    try:
        path = next(path for path, meta in preview.all_works() if meta.get('preview_session') == 3)
        assert preview.open_saved(path)
        pane = preview.active
        wait(app, lambda: pane.connected)
        pane.doc.segments = [Segment(0, 1, '첫 발화', 'A'), Segment(1, 2, '둘째 발화', 'B'),
                             Segment(2, 3, '셋째 발화', '미지정')]
        pane.refresh_table()
        themes = visual_theme_check(app, preview, pane)
        assert themes['light']['time_fields'] != themes['dark']['time_fields']
        assert themes['light']['speaker_row_colors'] != themes['dark']['speaker_row_colors']
        assert themes['light']['speaker_inks'][:2] == ['#75531a', '#205b99']
        assert themes['dark']['speaker_inks'][:2] == ['#dec28b', '#9ac9fc']
    finally:
        preview.close()
        app.processEvents()


def test_editor_uses_speaker_ink_and_merges_turns(tmp_path, monkeypatch):
    from yoho.row_editor_check import check_ink_editor
    from yoho.theme import speaker_style
    from PySide6.QtWidgets import QStyleOptionViewItem
    from PySide6.QtGui import QPalette

    monkeypatch.setattr(PreviewPreferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    app, preview = make_preview(tmp_path)
    try:
        path = next(path for path, meta in preview.all_works() if meta.get('preview_session') == 3)
        assert preview.open_saved(path)
        pane = preview.active
        wait(app, lambda: pane.connected)
        check_ink_editor(app, pane)
        for theme in ('light', 'dark'):
            preview.set_preview_theme(theme, persist=False)
            option = QStyleOptionViewItem()
            pane.table.itemDelegate().initStyleOption(option, pane.table.model().index(0, 2))
            assert option.palette.color(QPalette.ColorRole.Text) == QColor(speaker_style('A', pane.preferences)[1])
    finally:
        preview.close()
        app.processEvents()


def test_export_yoho_work_file_from_editor_and_library(tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    try:
        projects = {meta["preview_title"]: path for path, meta in preview.all_works()}
        first, second = projects["세 번째 상담"], projects["녹음 03"]
        assert preview.open_saved(first)
        pane = preview.active
        wait(app, lambda: pane.connected)
        pane.begin_correction(pane.doc.segments[0].id, 3)
        pane.table.itemDelegate().active_editor.setText("내보낼 YOHO 작업의 교정")

        def choose(dialog):
            assert [dialog.format.itemData(i) for i in range(dialog.format.count())] == [
                "counseling", "yoho", "txt", "srt", "csv", "project"]
            dialog.format.setCurrentIndex(1)
            assert dialog.timestamps.isHidden() and dialog.merge_consecutive.isHidden()
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ExportDialog, "exec", choose)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(tmp_path / "transfer"), ""))
        pane.export_btn.click()
        single = tmp_path / "transfer.yoho"
        document, view, meta, _ = preview.store.load(single)
        assert document.segments[0].text == "내보낼 YOHO 작업의 교정"
        assert document.resume_data == pane.doc.resume_data
        assert view["cell"]["segment_id"] == document.segments[0].id
        assert meta["audio_sha256"] == pane.workspace.identity.digest

        folder = tmp_path / "batch"
        folder.mkdir()
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args, **kwargs: str(folder))
        first_batch = preview.export_library([first, second])
        second_batch = preview.export_library([first, second])
        assert len(first_batch) == len(second_batch) == 2
        assert not set(first_batch) & set(second_batch)
        assert all(path.suffix == ".yoho" and preview.store.load(path)[0].segments for path in folder.iterdir())
    finally:
        preview.close()
        app.processEvents()


def test_preview_pages_reuse_navigation_correction_and_export(tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    try:
        preview.nav["clients"].click()
        assert preview.page == "clients" and preview.client_tree.topLevelItemCount() == 2
        client = preview.client_tree.topLevelItem(0)
        assert client.text(0) == "내담자 A" and client.text(1) == "4개 축어록"
        client.setExpanded(True)
        assert [client.child(i).text(0)[:3] for i in range(3)] == ["3회기", "2회기", "1회기"]
        activate(app, preview.client_tree, client.child(0))
        window = preview.active
        window.audio_output.setVolume(0)
        wait(app, lambda: window.connected and window.player.duration() > 0)
        assert preview.page == "editor" and window.table.rowCount() == 6
        assert window.progress.value() == window.speaker_meter.value() == 100

        table = window.table
        delegate = table.itemDelegate()
        revised = window.doc.segments[1]
        table.scrollToItem(table.item(1, 3))
        wait(app, lambda: (revised.id, 3) in window.revision_controls.visible)
        controls = window.revision_controls.visible[(revised.id, 3)]
        controls["ai"].click()
        assert revised.text == revised.versions["text"]["ai"]
        controls["user"].click()
        assert revised.text == revised.versions["text"]["user"]

        window.begin_correction(window.doc.segments[0].id, 3)
        assert delegate.editing_cell() == (0, 3)
        delegate.active_editor.setText("교정한 첫 문장")
        QTest.keyClick(delegate.active_editor, Qt.Key.Key_Return)
        wait(app, lambda: delegate.editing_cell() == (1, 3))
        assert window.doc.segments[0].text == "교정한 첫 문장"
        QTest.keyClick(delegate.active_editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        wait(app, lambda: delegate.editing_cell() == (0, 3))
        QTest.keyClick(delegate.active_editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        assert delegate.editing_cell() == (0, 3)
        QTest.keyClick(delegate.active_editor, Qt.Key.Key_Tab)
        wait(app, lambda: delegate.editing_cell() == (0, 4))
        QTest.keyClick(delegate.active_editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
        wait(app, lambda: delegate.editing_cell() == (0, 3))
        delegate.active_editor.setCursorPosition(len(delegate.active_editor.text()))
        QTest.keyClick(delegate.active_editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        assert "\n" in delegate.active_editor.text()
        # Use one full wheel step, as on an ordinary Windows wheel.
        wheel = QWheelEvent(QPointF(1, 1), QPointF(1, 1), QPoint(), QPoint(0, 120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        size = window.preferences.transcript_font_px
        QApplication.sendEvent(table.viewport(), wheel)
        assert window.preferences.transcript_font_px == size + 1
        table.columns.create_menu(4).actions()[0].trigger()
        assert table.columns.is_collapsed(4)
        table.columns.create_menu(4).actions()[0].trigger()
        assert not table.columns.is_collapsed(4)

        light_logo = preview.logo.pixmap().toImage()
        assert not light_logo.isNull()
        QTest.mouseClick(preview.theme_switch, Qt.MouseButton.LeftButton, pos=QPoint(17, 17))
        assert window.preferences.theme == "dark"
        dark_logo = preview.logo.pixmap().toImage()
        assert not dark_logo.isNull() and dark_logo != light_logo
        preview.nav["settings"].click()
        assert preview.theme_selector.currentData() == "dark"
        QTest.mouseClick(preview.theme_switch, Qt.MouseButton.LeftButton, pos=QPoint(56, 17))
        assert window.preferences.theme == "light"
        assert preview.logo.pixmap().toImage() == light_logo
        preview.activate_tab(window)
        output = tmp_path / "export.txt"
        monkeypatch.setattr(ExportDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kw: (str(output), ""))
        window.export_btn.click()
        assert "교정한 첫 문장" in output.read_text(encoding="utf-8-sig")
        assert window.workspace.manual_save()
    finally:
        preview.close()
        app.processEvents()


def test_preview_keeps_edits_without_audio_and_reconnects_only_a_match(tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    try:
        works = {meta["preview_title"]: path for path, meta in preview.all_works()}
        preview.nav["clients"].click()
        for index in range(preview.unclassified_tree.topLevelItemCount()):
            item = preview.unclassified_tree.topLevelItem(index)
            if "녹음 03" in item.text(0):
                activate(app, preview.unclassified_tree, item)
                break
        window = preview.active
        window.audio_output.setVolume(0)
        assert preview.page == "editor" and not window.connected
        assert not window.play_btn.isEnabled() and window.export_btn.isEnabled()
        window.begin_correction(window.doc.segments[0].id, 3, play=True)
        window.table.itemDelegate().active_editor.setText("녹음 없이 먼저 교정")
        assert window.save_work()
        assert window.save_details("내담자 A", 4)
        assert preview.open_saved(works["세 번째 상담"])
        assert preview.active is not window
        wait(app, lambda: preview.active.relink_task is None)
        assert preview.open_saved(works["녹음 03"])
        assert preview.active is window and preview.tabs.count() == 2
        wait(app, lambda: window.table.itemDelegate().editing_cell() == (0, 3))
        assert window.doc.segments[0].text == "녹음 없이 먼저 교정" and not window.connected
        window.connect_audio(tmp_path / "example-recordings" / "예시-재생용.wav")
        wait(app, lambda: window.relink_task is None)
        assert not window.connected and "다른 녹음" in window.connection_text.text()
        window.example_relink_button.click()
        wait(app, lambda: window.connected and window.player.duration() > 0)
        assert window.doc.segments[0].text == "녹음 없이 먼저 교정"
        assert window.table.itemDelegate().editing_cell() == (0, 3)
        window.play_segment(0)
        wait(app, lambda: window.player.position() > 100)
        assert window.workspace.manual_save()
        meta = window.workspace.store.inspect(works["녹음 03"])
        assert Path(meta["audio_path"]) == window.example_audio
        preview.show_page("clients")
        assert preview.client_tree.topLevelItem(0).child(0).text(0).startswith("4회기")
    finally:
        preview.close()
        app.processEvents()


def test_client_sorting_drag_classification_and_single_transcription(tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    running = None
    try:
        assert list(preview.nav) == ["home", "clients", "settings"]
        preview.show_page("clients")
        first = preview.catalog.change_name("가나다")
        second = preview.catalog.change_name("파랑")
        with pytest.raises(ValueError, match="같은 이름"):
            preview.catalog.change_name("  가나다  ", key=second)
        preview.refresh_library()
        tree = preview.client_tree
        target = tree.topLevelItem(0)
        assert target.data(0, ROLE) == first and target.text(1) == "0개 축어록"
        source = preview.unclassified_tree.topLevelItem(0)
        path = source.data(0, ROLE + 1)
        at = tree.visualItemRect(target).center()
        mime = QMimeData()
        mime.setData(WORK_MIME, json.dumps({"clients": [], "works": [path]}).encode("utf-8"))
        QApplication.sendEvent(tree.viewport(), QDragEnterEvent(at, Qt.DropAction.MoveAction, mime,
                                                               Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        drop = QDropEvent(QPointF(at), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(tree.viewport(), drop)
        assert drop.isAccepted()
        target = tree.topLevelItem(0)
        assert target.text(1) == "1개 축어록" and target.isExpanded()
        assert target.child(0).data(0, ROLE + 1) == path
        assert preview.unclassified_tree.topLevelItemCount() == 1

        by_title = {meta["preview_title"]: work for work, meta in preview.all_works()}
        assert preview.open_saved(by_title["두 번째 상담"])
        running = preview.active
        wait(app, lambda: running.connected)
        running.worker = SimpleNamespace()
        running.job_panel.start("convert")
        preview.job_changed()
        assert preview.spin_timer.isActive()
        assert preview.open_saved(by_title["세 번째 상담"])
        editing = preview.active
        wait(app, lambda: editing.connected)
        preview.job_changed()
        assert editing is not running and preview.tabs.count() == 2
        assert not editing.transcribe_btn.isEnabled()
        index = preview.tab_index(running)
        angle = preview.spin_angle
        wait(app, lambda: preview.spin_angle != angle)
        assert "전사 중" in preview.tabs.tabToolTip(index)
        editing.begin_correction(editing.doc.segments[0].id, 3)
        editing.table.itemDelegate().active_editor.setText("다른 탭을 전사하는 동안 편집")
        preview.activate_tab(running)
        assert editing.doc.segments[0].text == "다른 탭을 전사하는 동안 편집"
        preview.activate_tab(editing)
        assert editing.table.itemDelegate().editing_cell() == (0, 3)
        running.worker = None
        running.job_panel.finish()
        preview.job_changed()
        assert not preview.spin_timer.isActive() and editing.transcribe_btn.isEnabled()
    finally:
        if running is not None:
            running.worker = None
        preview.close()
        app.processEvents()
from yoho.workbench_management import ClientCatalog


def test_inline_names_trash_and_history_preserve_projects(tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    try:
        preview.show_page("clients")
        preview.add_client.click()
        assert preview.name_editor.selectedText() == "내담자"
        QTest.keyClick(preview.name_editor, Qt.Key.Key_Return)
        assert preview.name_editor is None
        original = next(key for key, name in preview.catalog.clients.items() if name == "내담자")
        preview.add_client.click()
        QTest.keyClick(preview.name_editor, Qt.Key.Key_Return)
        assert preview.name_editor is not None and "같은 이름" in preview.management_feedback.text()
        preview.name_editor.setText("가나다")
        QTest.keyClick(preview.name_editor, Qt.Key.Key_Return)
        assert preview.name_editor is None and preview.client_tree.topLevelItem(0).text(0) == "가나다"
        key = preview.client_tree.topLevelItem(0).data(0, ROLE)
        menu = preview.library_menu([key], [])
        assert [action.text() for action in menu.actions()] == ["이름 변경", "내담자만 삭제", "내담자와 축어록 모두 삭제"]
        menu.actions()[0].trigger()
        preview.name_editor.setText("내담자")
        QTest.keyClick(preview.name_editor, Qt.Key.Key_Return)
        assert preview.name_editor is not None and preview.catalog.clients[original] == "내담자"
        QTest.keyClick(preview.name_editor, Qt.Key.Key_Escape)
        assert preview.name_editor is None

        works = {meta["preview_title"]: path for path, meta in preview.all_works()}
        classified = works["세 번째 상담"]
        owner = preview.catalog.owner(classified)
        tree = preview.client_tree
        parent = next(tree.topLevelItem(row) for row in range(tree.topLevelItemCount())
                      if tree.topLevelItem(row).data(0, ROLE) == owner)
        parent.setExpanded(True)
        app.processEvents()
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(parent.child(0)).center())
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier,
                         pos=tree.visualItemRect(parent.child(2)).center())
        assert len(tree.selection()[1]) == 3
        move = QMimeData()
        move.setData(WORK_MIME, json.dumps({"clients": [], "works": [str(classified)]}).encode("utf-8"))
        unclassified = preview.unclassified_tree.viewport()
        at = unclassified.rect().center()
        QApplication.sendEvent(unclassified, QDragEnterEvent(at, Qt.DropAction.MoveAction, move,
                                                             Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        drop = QDropEvent(QPointF(at), Qt.DropAction.MoveAction, move, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(unclassified, drop)
        assert drop.isAccepted() and preview.catalog.owner(classified) is None
        preview.undo_button.click()
        assert preview.catalog.owner(classified) == owner
        assert preview.catalog.session(classified, preview.store.inspect(classified)) == 3
        preview.assign_files((classified,), key)
        assert preview.catalog.owner(classified) == key
        assert preview.catalog.session(classified, preview.store.inspect(classified)) is None
        preview.undo_button.click()
        assert preview.trash_selection([owner], [])
        assert classified.exists() and preview.catalog.owner(classified) is None
        preview.client_tree.setFocus()
        QTest.keyClick(preview.client_tree, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert preview.catalog.owner(classified) == owner
        assert preview.store.inspect(classified)["preview_session"] == 3
        QTest.keyClick(preview.client_tree, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        assert preview.catalog.owner(classified) is None
        preview.undo_button.click()

        second = works["녹음 03"]
        mime = QMimeData()
        mime.setData(WORK_MIME, json.dumps({"clients": [], "works": [str(classified), str(second)]}).encode("utf-8"))
        at = preview.trash_target.rect().center()
        QApplication.sendEvent(preview.trash_target, QDragEnterEvent(at, Qt.DropAction.MoveAction, mime,
                                                                     Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        drop = QDropEvent(QPointF(at), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(preview.trash_target, drop)
        assert drop.isAccepted() and classified.exists() and second.exists()
        assert preview.catalog.trashed(classified) and preview.catalog.trashed(second)
        assert not preview.open_saved(classified)
        preview.undo_button.click()
        assert not preview.catalog.trashed(classified) and not preview.catalog.trashed(second)
        monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
        assert preview.trash_selection([owner], [], include_related=True)
        assert preview.catalog.trashed(classified) and owner not in preview.catalog.clients
        preview.undo_button.click()
        assert preview.catalog.owner(classified) == owner and not preview.catalog.trashed(classified)
    finally:
        preview.close()
        app.processEvents()


def test_batch_export_defaults_to_creation_date_and_never_collides(tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    try:
        preview.show_page("clients")
        works = {meta["preview_title"]: (path, meta) for path, meta in preview.all_works()}
        assigned, meta = works["세 번째 상담"]
        unspecified, secondary = works["녹음 02"]
        missing, tertiary = works["녹음 03"]
        # Change save time and prove that filenames still use each file's creation date.
        preview.store.save(assigned, None, {}, {"created_ns": 1704067200000000000})
        date = datetime.fromtimestamp(1704067200).strftime("%Y-%m-%d")
        date2 = datetime.fromtimestamp(secondary["created_ns"] / 1e9).strftime("%Y-%m-%d")
        date3 = datetime.fromtimestamp(tertiary["created_ns"] / 1e9).strftime("%Y-%m-%d")
        created = []

        def choose(dialog):
            created.append(dialog.windowTitle())
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ExportDialog, "exec", choose)
        directory = tmp_path / "exports"
        directory.mkdir()
        original = directory / f"내담자 A_3회기_{date}.txt"
        original.write_text("기존 출력", encoding="utf-8")
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args, **kw: str(directory))
        menu = preview.library_menu([], [assigned, unspecified, missing])
        menu.actions()[-1].trigger()
        assert created == ["축어록 3개 내보내기"]
        assert original.read_text(encoding="utf-8") == "기존 출력"
        assert {path.name for path in directory.iterdir()} == {
            original.name, f"내담자 A_3회기_{date} (2).txt", f"녹음 02_{date2}.txt", f"녹음 03_{date3}.txt"
        }
        assigned_text = (directory / f"내담자 A_3회기_{date} (2).txt").read_text(encoding="utf-8-sig")
        assert assigned_text.startswith('내담자: 내담자 A\n회기: 3회기\n전체 상담 시간: ')
        unassigned_text = (directory / f"녹음 03_{date3}.txt").read_text(encoding="utf-8-sig")
        assert unassigned_text.startswith('내담자: 미지정\n회기: 미지정\n') and '상담자1' in unassigned_text
    finally:
        preview.close()
        app.processEvents()


def test_management_history_keeps_last_ten_and_home_click_opens_picker(tmp_path, monkeypatch):
    catalog = ClientCatalog(tmp_path / "history.json")
    for number in range(12):
        catalog.change_name(f"이름 {number}")
    catalog = ClientCatalog(tmp_path / "history.json")
    assert len(catalog.data["history"]) == 10
    for _ in range(10):
        assert catalog.replay(False)
    assert set(catalog.clients.values()) == {"이름 0", "이름 1"}
    assert not catalog.replay(False)
    assert catalog.replay(True)
    catalog.change_name("새 이름")
    assert catalog.history_step(True) is None

    app, preview = make_preview(tmp_path / "home")
    try:
        opened = []
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (opened.append(args[-1]) or "", ""))
        assert preview.home_drop.message.text() == "오디오 파일을 여기에 놓아주세요"
        assert [item.text() for item in preview.home_drop.findChildren(QLabel, "formatChip")] == ["mp3", "wav", "m4a"]
        QTest.mouseClick(preview.home_drop, Qt.MouseButton.LeftButton)
        assert len(opened) == 1 and "*.mp3" in opened[0]
    finally:
        preview.close()
        app.processEvents()


def test_unified_undo_follows_edit_order_across_tabs_and_survives_reopening(tmp_path, monkeypatch):
    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    try:
        works = dict((meta["preview_title"], path) for path, meta in preview.all_works())
        path, other = works["세 번째 상담"], works["녹음 02"]
        assert preview.open_saved(path)
        pane = preview.active
        app.processEvents()
        row = pane.doc.segments[0]
        original = row.text
        pane.begin_correction(row.id, 3, play=False)
        editor = pane.table.itemDelegate().active_editor
        editor.setText("첫 번째 축어록의 수정")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        app.processEvents()
        owner = preview.catalog.owner(path)
        preview.assign_files((path,), None)
        assert preview.catalog.owner(path) is None
        assert preview.open_saved(other)
        other_pane = preview.active
        app.processEvents()
        other_row = other_pane.doc.segments[0]
        other_text = other_row.text
        other_pane.begin_correction(other_row.id, 3, play=False)
        other_editor = other_pane.table.itemDelegate().active_editor
        other_editor.setText("두 번째 축어록에서 편집 중")
        QTest.keyClick(other_editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert other_row.text == other_text
        QTest.keyClick(other_pane.table, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert preview.catalog.owner(path) == owner and row.text == "첫 번째 축어록의 수정"
        assert preview.close_tab(preview.tab_index(pane))
        preview.show_page("clients")
        preview.undo_button.click()
        app.processEvents()
        assert preview.active.workspace.path == path and preview.active.doc.segments[0].text == original
        assert preview.active.table.itemDelegate().active_editor.segment_id == row.id
        preview.redo_button.click()
        assert preview.active.doc.segments[0].text == "첫 번째 축어록의 수정"
        assert preview.close()

        app, preview = make_preview(tmp_path)
        preview.undo_button.click()
        app.processEvents()
        assert preview.active.workspace.path == path and preview.active.doc.segments[0].text == original
    finally:
        preview.close()
        app.processEvents()


def test_merge_review_speaker_group_across_transcript_and_undo_after_reopening(tmp_path, monkeypatch):
    from copy import deepcopy
    from yoho.dialogs import SpeakerMergeDialog
    from yoho.domain import Segment
    from yoho.review_warnings import SPEAKER, TAIL, visible_warning

    monkeypatch.setattr(PreviewPreferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    app, preview = make_preview(tmp_path)
    try:
        audio = tmp_path / 'source.wav'
        sample_recording(audio, 620)
        assert preview.load_path(audio)
        pane = preview.active
        wait(app, lambda: pane.workspace.path is not None)
        path = pane.workspace.path
        group = '확인 · 431.9/A'
        other_group = '확인 · 431.9/B'
        pane.doc.speaker_names.update({'A': '상담자', 'B': '내담자'})
        pane.doc.segments = [
            Segment(0, 1, '먼저 확인할 말', group, review_warnings={'speaker': SPEAKER, 'text': TAIL}),
            Segment(1, 2, '기존 내담자의 말', 'B'),
            Segment(2, 3, '다른 확인 그룹의 말', other_group, review_warnings={'speaker': SPEAKER}),
            Segment(3, 4, '같은 그룹의 뒤쪽 말', group, expression='숨을 고르며', review_warnings={'speaker': SPEAKER}),
            Segment(4, 5, '화자 미지정인 말', '미지정', review_warnings={'speaker': SPEAKER}),
        ]
        pane.refresh_table()
        original = deepcopy(pane.doc)
        prompts = []

        def select_target(dialog):
            prompts.append(dialog.findChild(QLabel).text())
            assert {dialog.target.itemText(i) for i in range(dialog.target.count())} == {'A · 상담자', 'B · 내담자'}
            dialog.target.setCurrentIndex(dialog.target.findData('B'))
            return QDialog.DialogCode.Accepted

        assert pane.table.item(0, 2).text() == '확인 1' and pane.table.item(2, 2).text() == '확인 2'
        monkeypatch.setattr(SpeakerMergeDialog, 'exec', select_target)
        menu = pane.transcript_row_menu(0)
        next(action for action in menu.actions() if action.text() == '확인 그룹 전체 병합…').trigger()
        wait(app, lambda: pane.doc.segments[3].speaker == 'B')
        assert prompts == [f'확인 1  ·  {group}  ·  2줄']
        step = preview.catalog.history_step(False)
        assert step['title'] == '확인 그룹 화자 병합'
        assert set(step['cell']['speaker_merge']) == {original.segments[i].id for i in (0, 3)}

        pane.apply_partial(original)
        assert [row.speaker for row in pane.doc.segments] == ['B', 'B', other_group, 'B', '미지정']
        assert all(row.speaker_edited and row.versions['speaker']['ai'] == group
                   and not visible_warning(row, 2) for row in (pane.doc.segments[0], pane.doc.segments[3]))
        assert visible_warning(pane.doc.segments[0], 3) == TAIL
        assert visible_warning(pane.doc.segments[2], 2) == SPEAKER
        assert [(row.id, row.start, row.end, row.text, row.expression) for row in pane.doc.segments] == [
            (row.id, row.start, row.end, row.text, row.expression) for row in original.segments]

        assert preview.close_tab(preview.tab_index(pane))
        assert preview.open_saved(path)
        pane = preview.active
        assert [row.speaker for row in pane.doc.segments] == ['B', 'B', other_group, 'B', '미지정']
        QTest.keyClick(pane.table, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert [row.speaker for row in pane.doc.segments] == [group, 'B', other_group, group, '미지정']
        assert visible_warning(pane.doc.segments[0], 2) == SPEAKER
        QTest.keyClick(pane.table, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        assert [row.speaker for row in pane.doc.segments] == ['B', 'B', other_group, 'B', '미지정']
    finally:
        preview.close()
        app.processEvents()


def test_finished_editor_fold_replay_review_and_playhead_reopen(tmp_path, monkeypatch):
    from yoho.domain import Segment
    from yoho.review_warnings import SPEAKER

    monkeypatch.setattr(PreviewPreferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    app, preview = make_preview(tmp_path)
    try:
        audio = tmp_path / 'listen.wav'
        sample_recording(audio, 420)
        assert preview.open_source(audio)
        pane = preview.active
        wait(app, lambda: pane.workspace.path is not None and pane.player.isSeekable())
        assert pane.focus_toggle.isHidden()
        path = pane.workspace.path
        pane.doc.segments = [Segment(1, 3, '하나', 'A'), Segment(3, 5, '둘', '확인 · 8/B',
                             review_warnings={'speaker': SPEAKER}), Segment(5, 9, '셋', 'B')]
        pane.refresh_table()
        pane.update_editor_header()
        assert pane.focus_toggle.isVisible() and pane.transcription_actions.isVisible()
        pane.focus_toggle.click()
        assert pane.playback.isVisible() and pane.table.isVisible() and pane.focus_toggle.isVisible()
        assert all(w.isHidden() for w in (pane.transcription_actions,
                                         pane.workspace.panel, pane.editor_drop, pane.status))
        assert preview.density_selector.currentData() == 'compact'
        preview.density_selector.setCurrentIndex(preview.density_selector.findData('spacious'))
        assert preview.preferences.layout_density == 'spacious' and pane.focus_toggle.isChecked()
        pane.focus_toggle.click()
        assert pane.transcription_actions.isVisible() and pane.editor_drop.isVisible()
        pane.next_review.click()
        assert pane.table.currentRow() == 1 and pane.table.currentColumn() == 2
        pane.table.itemDelegate().close_active()
        pane.begin_correction(pane.doc.segments[1].id, 3)
        editor = pane.table.itemDelegate().active_editor
        editor.setText('검토 중')
        editor.setSelection(0, 2)
        preview.activateWindow()
        editor.setFocus()
        app.processEvents()
        assert editor.hasFocus(), QApplication.focusWidget()
        QTest.mouseClick(pane.replay_button, Qt.MouseButton.LeftButton)
        assert editor.hasFocus() and editor.selectedText() == '검토'
        QTest.keyClick(editor, Qt.Key.Key_F4, Qt.KeyboardModifier.ShiftModifier)
        assert pane.segment_end == 6000 and editor.selectedText() == '검토'
        QTest.keyClick(editor, Qt.Key.Key_F4)
        assert pane.segment_end == 5000
        QTest.keyClick(editor, Qt.Key.Key_Return)
        wait(app, lambda: pane.table.currentRow() == 2)
        assert pane.doc.segments[1].text == '검토 중' and not pane.next_review.isVisible()
        pane.player.pause()
        pane.seek_to(11500)
        pane.workspace.mark(data=True)
        assert preview.close_tab(preview.tab_index(pane))
        assert preview.open_saved(path)
        pane = preview.active
        wait(app, lambda: pane.connected and pane.player.position() == 11500)
        assert pane.seek.value() == 11500 and pane.clock.text() == '00:00:11.500'
        pane.toggle_play()
        wait(app, lambda: pane.player.position() > 11520)
        assert pane.player.position() < 12500
        preview.show_page('clients')
        rect = preview.unclassified_tree.geometry()
        origin = preview.unclassified_tree.mapTo(preview, QPoint())
        preview.notify_completed(pane, '전사 완료')
        app.processEvents()
        assert preview.completion_banner.isVisible() and preview.unclassified_tree.geometry() == rect
        assert preview.unclassified_tree.mapTo(preview, QPoint()) == origin
    finally:
        preview.close()
        app.processEvents()


def test_export_preview_shows_first_two_rendered_turns(tmp_path):
    from yoho.domain import Segment, Transcript

    app = QApplication.instance() or QApplication([])
    doc = Transcript('a.wav', [Segment(0, 1, '처음', 'A'), Segment(1, 2, '연속', 'A'),
                               Segment(2, 3, '응답', 'B'), Segment(3, 4, '다음', 'A')])
    dialog = ExportDialog()
    dialog.set_preview(doc, '김', 4, False)
    dialog.show()
    try:
        assert dialog.preview_text.toPlainText() == '내담자: 김\n회기: 4회기\n\nA1: 처음 연속\n\nB1: 응답'
        dialog.merge_consecutive.click()
        dialog.timestamps.click()
        assert '00:00:01.000' in dialog.preview_text.toPlainText()
        assert 'A2: 연속' in dialog.preview_text.toPlainText() and '응답' not in dialog.preview_text.toPlainText()
        dialog.format.setCurrentIndex(dialog.format.findData('yoho'))
        assert dialog.preview_text.isHidden()
    finally:
        dialog.close()
        app.processEvents()


def test_trash_is_recoverable_beyond_history_limit_and_purges_only_after_confirmation(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QListWidget

    monkeypatch.setattr(PreviewPreferences, "path", staticmethod(lambda: tmp_path / "preferences.json"))
    app, preview = make_preview(tmp_path)
    answers = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes))
    notices = []

    def warning(_parent, title, text, *args):
        notices.append((title, text, args))
        return next(answers)

    monkeypatch.setattr(QMessageBox, "warning", warning)
    try:
        works = {meta["preview_title"]: (path, meta) for path, meta in preview.all_works()}
        kept, _ = works["세 번째 상담"]
        removed, meta = works["녹음 02"]
        original_audio = Path(meta['audio_path'])
        exported = tmp_path / 'external-export.yoho'
        preview.store.copy_work(removed, exported)
        assert preview.trash_selection((), (kept,))
        for index in range(11):
            preview.catalog.change_name(f"새 내담자 {index}")
        assert all(step['title'] != "축어록 1개 휴지통" for step in preview.catalog.data['history'])

        def restore_item(dialog):
            files = dialog.findChild(QListWidget)
            assert files.count() == 1 and files.item(0).data(Qt.ItemDataRole.UserRole) == kept.stem
            files.item(0).setSelected(True)
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(QDialog, "exec", restore_item)
        preview.trash_view.click()
        assert not preview.catalog.trashed(kept)

        assert preview.open_saved(removed)
        pane = preview.active
        app.processEvents()
        pane.begin_correction(pane.doc.segments[0].id, 3, play=False)
        editor = pane.table.itemDelegate().active_editor
        editor.setText("삭제할 작업의 편집 이력")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        app.processEvents()
        progress = Path(str(removed) + '.progress.json')
        progress.write_text('{}', encoding='utf-8')
        assert preview.trash_selection((), (removed,))
        assert kept.exists() and removed.exists() and progress.exists()
        if sys.platform == 'win32':
            with monkeypatch.context() as tray:
                tray.setattr(preview, 'preview', False)
                tray.setattr(preview, 'ensure_tray', lambda: object())
                assert not preview.close()
                assert not preview.isVisible() and not notices and removed.exists()
            preview.show()
        assert not preview.close()
        assert removed.exists() and progress.exists() and preview.isVisible()
        assert preview.close()
        assert kept.exists() and not removed.exists() and not progress.exists()
        assert exported.exists() and original_audio.exists()
        assert len(notices) == 2 and all('1개가 영구 삭제' in body for _, body, _ in notices)
        catalog = ClientCatalog(preview.catalog.path)
        assert not catalog.trashed(removed)
        assert all(step.get('work') != removed.stem for step in catalog.data['history'])
        assert "삭제할 작업의 편집 이력" not in catalog.path.read_text(encoding="utf-8")
    finally:
        if preview.isVisible():
            preview.catalog.restore(preview.catalog.data['trash'])
            preview.close()
        app.processEvents()
