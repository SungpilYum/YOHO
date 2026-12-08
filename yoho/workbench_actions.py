"""Inline names, selection commands, trash, and export for the preview library."""
from dataclasses import asdict
from functools import partial
from pathlib import Path
from sqlite3 import Error as SQLiteError

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QLabel,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QVBoxLayout)

from .domain import Segment
from .transcript_rows import RowEdit
from .workbench_management import EXTENSIONS, ExportOptions, export_batch_file, export_stem
from .workbench_navigation import InlineNameEdit, ROLE
from yoho.resume import recover_progress
from yoho.workspace import AudioIdentity


class LibraryActions:
    def edit_client_name(self, key=None):
        if self.name_editor is not None:
            self.name_editor.setFocus()
            return
        tree = self.client_tree
        item = None
        if key is None:
            item = tree.add_client("", "", 0, self.colors)
            tree.takeTopLevelItem(tree.indexOfTopLevelItem(item))
            tree.insertTopLevelItem(0, item)
        else:
            item = next((tree.topLevelItem(row) for row in range(tree.topLevelItemCount())
                         if tree.topLevelItem(row).data(0, ROLE) == key), None)
            if item is None:
                return
        tree.setCurrentItem(item)
        editor = InlineNameEdit(self.catalog.clients.get(key, "내담자"))
        editor.setAccessibleName("내담자 이름 입력")
        self.name_editor = editor
        self.name_key = key
        tree.setItemWidget(item, 0, editor)
        item.setText(0, "")
        editor.returnPressed.connect(self.save_client_name)
        editor.cancelled.connect(self.cancel_client_name)
        self.feedback("Enter 저장 · Esc 취소")
        editor.setFocus()
        editor.selectAll()

    def save_client_name(self):
        editor = self.name_editor
        if editor is None:
            return
        try:
            key = self.catalog.change_name(editor.text(), self.name_key)
        except (OSError, ValueError) as error:
            self.feedback(str(error))
            editor.setFocus()
            editor.selectAll()
            return
        self.name_editor = None
        self.refresh_managed_items(expand=key)

    def cancel_client_name(self):
        if self.name_editor is not None:
            self.name_editor = None
            self.feedback("")
            self.refresh_library()

    def library_menu(self, clients, paths):
        menu = QMenu(self)
        if len(clients) == 1 and not paths:
            menu.addAction("이름 변경", lambda: self.edit_client_name(clients[0]))
        if clients:
            menu.addAction("내담자만 삭제", lambda: self.trash_selection(clients, ()))
            menu.addAction("내담자와 축어록 모두 삭제", lambda: self.trash_selection(clients, paths, include_related=True))
        if paths:
            menu.addAction("축어록 삭제" if not clients else "선택 항목 삭제",
                           lambda: self.trash_selection(clients, paths))
        export_paths = self.selected_works(clients, paths)
        if export_paths:
            if menu.actions():
                menu.addSeparator()
            menu.addAction("내보내기…" if len(export_paths) == 1 else f"축어록 {len(export_paths)}개 내보내기…",
                           lambda: self.export_library(export_paths))
        return menu

    def show_library_menu(self, position, clients, paths):
        menu = self.library_menu(clients, paths)
        if menu.actions():
            menu.exec(position)
        menu.deleteLater()

    def selected_works(self, clients, paths):
        names, files = set(clients), {path.resolve() for path in paths}
        return [path for path, _ in self.all_works()
                if path.resolve() in files or self.catalog.owner(path) in names]

    def assign_files(self, paths, key):
        if self.name_editor is not None:
            self.cancel_client_name()
        paths = self.selected_works((), paths)
        if not paths:
            return
        try:
            changed = self.catalog.assign(paths, key)
        except (OSError, ValueError) as error:
            self.feedback(str(error))
            return
        if changed:
            self.refresh_managed_items(expand=key)

    def prepare_trash(self, paths):
        targets = {path.resolve() for path in paths}
        open_tabs = [pane for pane in self.panes() if pane.workspace.path in targets]
        if any(pane.worker is not None for pane in open_tabs):
            self.feedback("진행 중인 전사나 분석을 끝내거나 중단한 뒤 삭제하세요.")
            return False
        return all(self.close_tab(self.tab_index(pane)) for pane in open_tabs)

    def trash_selection(self, clients, paths, include_related=False):
        self.cancel_client_name()
        clients = [key for key in dict.fromkeys(clients) if key in self.catalog.clients]
        related = self.selected_works(clients, ()) if clients else []
        to_trash = self.selected_works(clients if include_related else (), paths)
        if not clients and not to_trash:
            return False
        if include_related and to_trash:
            answer = QMessageBox.question(self, "내담자와 축어록 삭제",
                f"내담자 {len(clients)}명과 축어록 {len(to_trash)}개를 삭제할까요? 삭제한 축어록은 되돌릴 수 있습니다.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return False
        if not self.prepare_trash(to_trash):
            return False
        try:
            changed = self.catalog.delete(clients, to_trash, related_paths=related)
        except OSError as error:
            self.feedback(str(error))
            return False
        if changed:
            self.refresh_managed_items()
        return changed

    def show_trash(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("휴지통")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("선택한 축어록을 복원할 수 있습니다. YOHO를 종료하면 휴지통을 비웁니다."))
        files = QListWidget(dialog)
        files.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        for path, meta in self.all_works(trashed=True):
            item = QListWidgetItem(self.title_for(path, meta), files)
            item.setData(Qt.ItemDataRole.UserRole, path.stem)
        layout.addWidget(files)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        restore = buttons.addButton("선택 복원", QDialogButtonBox.ButtonRole.AcceptRole)
        restore.setEnabled(False)
        files.itemSelectionChanged.connect(lambda: restore.setEnabled(bool(files.selectedItems())))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                self.catalog.restore(item.data(Qt.ItemDataRole.UserRole) for item in files.selectedItems())
            except OSError as error:
                self.feedback(str(error))
            else:
                self.refresh_managed_items()

    def record_work_edit(self, path, change):
        if path is None:
            return
        rows = isinstance(change, RowEdit)
        title = "축어록 행 편집"
        if isinstance(change, dict) and 'speaker_merge' in change:
            title = "확인 그룹 화자 병합"
        elif not rows:
            before, after = change[2:4]
            edited = any(value[:3] != after[column][:3] for column, value in before.items())
            title = "축어록 셀 편집" if edited else "축어록 확인"
        try:
            self.catalog.append_history({"title": title, "work": path.stem,
                                         "rows" if rows else "cell": asdict(change) if rows else change})
        except OSError as error:
            self.feedback(str(error))
            return
        self.update_history_buttons()

    def feedback(self, message):
        self.management_feedback.setText(message)

    def refresh_managed_items(self, expand=None):
        self.refresh_library(expand=expand)
        for pane in self.panes():
            if pane.workspace.identity is not None:
                pane.workspace.items = {item["path"]: item for item in self.store.list(pane.workspace.identity)}
                pane.workspace.refresh_list(select=str(pane.workspace.path))
            pane.update_editor_header()
        self.update_history_buttons()
        step = self.catalog.history_step(False)
        if step:
            self.feedback(step["title"])

    def update_history_buttons(self):
        for button, forward, title in ((self.undo_button, False, "되돌리기"),
                                       (self.redo_button, True, "다시 실행")):
            step = self.catalog.history_step(forward)
            button.setEnabled(bool(step))
            button.setToolTip(f"{step['title']} {title}" if step else title)
        self.trash_view.setText(f"휴지통 보기 ({sum(bool(value) for value in self.catalog.data['trash'].values())})")

    def replay_work_edit(self, step, forward):
        target = next((path.resolve() for path in self.store.work_files() if path.stem == step["work"]), None)
        if target is None:
            self.catalog.discard_history_step(forward)
            self.update_history_buttons()
            self.feedback("작업 파일이 없어 해당 편집을 이력에서 제외했습니다.")
            return False
        if not self.open_saved(target, restore_view=False):
            self.feedback("이력을 적용할 축어록을 열 수 없습니다.")
            return False
        pane = self.active
        if "rows" in step and pane.worker is not None:
            self.feedback("진행 중인 작업을 마친 뒤 편집을 되돌릴 수 있습니다.")
            return False
        if "rows" in step:
            fields = step["rows"]
            entry = RowEdit(**{**fields, **{name: tuple(Segment(**row) for row in fields[name])
                                          for name in ("before", "after")}})
        else:
            entry = step["cell"]
        if not pane.apply_correction(entry, forward):
            if pane.worker is None:
                self.catalog.discard_history_step(forward)
                self.update_history_buttons()
                self.feedback("축어록의 편집 위치가 바뀌어 해당 편집을 이력에서 제외했습니다.")
            else:
                self.feedback("해당 편집 위치를 찾지 못했습니다. 작업이 끝난 뒤 다시 시도하세요.")
            return False
        try:
            if not pane.workspace.flush():
                pane.apply_correction(entry, not forward)
                return False
            self.catalog.replay(forward)
        except OSError:
            pane.apply_correction(entry, not forward)
            pane.workspace.flush()
            raise
        return True

    def replay_management(self, forward):
        if self.active is not None and self.page == "editor":
            self.active.table.itemDelegate().commit_active()
        step = self.catalog.history_step(forward)
        if not step:
            return False
        self.cancel_client_name()
        marked = set()
        for section, stem, before, after in step.get("changes", ()):
            if section == "trash" and (after if forward else before) == [True, True]:
                marked.add(stem)
        if marked and not self.prepare_trash([path for path, _ in self.all_works() if path.stem in marked]):
            return False
        try:
            if "work" in step:
                if not self.replay_work_edit(step, forward):
                    return False
            else:
                self.catalog.replay(forward)
        except OSError as error:
            self.feedback(str(error))
            return False
        self.refresh_managed_items()
        self.feedback(f"{'다시 실행' if forward else '되돌리기'} · {step['title']}")
        return True

    def export_library(self, paths):
        targets = self.selected_works((), paths)
        if not targets:
            return []
        from yoho.dialogs import ExportDialog

        dialog = ExportDialog(self, allow_work_file=not any(
            pane.workspace.path in targets and pane.worker is not None for pane in self.panes()))
        dialog.setObjectName("previewLibraryExport")
        dialog.setWindowTitle(f"축어록 {len(targets)}개 내보내기")
        path = targets[0]
        pane = next((p for p in self.panes() if p.workspace.path == path), None)
        try:
            if pane is not None:
                pane.table.itemDelegate().commit_active()
                doc, meta = pane.doc, self.store.inspect(path)
            else:
                doc, _, meta, _ = self.store.load(path)
                doc = recover_progress(doc, path, AudioIdentity(meta["audio_sha256"], meta["audio_size"], 0, 0))
            dialog.set_preview(doc, self.client_name(path) or '', self.catalog.session(path, meta),
                               self.preferences.filler_parentheses, self.title_for(path, meta) if len(targets) > 1 else '')
        except (OSError, SQLiteError, ValueError, TypeError, KeyError):
            pass  # An unreadable work is reported by the export loop alongside any other selections.
        heading = QLabel(dialog.windowTitle())
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setObjectName("previewSection")
        dialog.layout().insertWidget(0, heading)
        dialog.note.setText("같은 형식과 옵션으로 선택한 축어록을 각각 저장합니다." if len(targets) > 1 else
                            "형식과 옵션을 선택하고 저장 위치를 지정하세요.")
        buttons = dialog.findChild(QDialogButtonBox)
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setText("내보내기")
        save.setObjectName("previewPrimary")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return []
        options = ExportOptions.from_dialog(dialog, self.preferences.filler_parentheses)
        extension = EXTENSIONS[options.kind]
        is_work_file = options.kind == "yoho"
        for pane in self.panes():
            if pane.workspace.path in targets:
                if is_work_file and pane.worker is not None:
                    QMessageBox.warning(self, "내보내기", "전사나 분석을 완료하거나 중단한 다음 YOHO 파일을 내보내세요.")
                    return []
                pane.table.itemDelegate().commit_active()
                if not pane.workspace.flush(checkpoint=True):
                    return []
        exports = []
        skipped = []
        for path in targets:
            try:
                if is_work_file:
                    meta = self.store.inspect(path)
                    write = partial(self.store.copy_work, path, include_progress=True)
                else:
                    doc, _, meta, _ = self.store.load(path)
                    doc = recover_progress(doc, path, AudioIdentity(meta["audio_sha256"], meta["audio_size"], 0, 0))
                title = self.title_for(path, meta)
                client = self.client_name(path)
                session = self.catalog.session(path, meta)
                if not is_work_file and options.kind != "project" and not doc.segments:
                    skipped.append(f"{title} · 내보낼 내용이 없습니다.")
                    continue
                if not is_work_file:
                    write = partial(options.write, doc, client=client or '', session=session)
                stem = export_stem(title, client, session, meta.get("created_ns") or meta["saved_ns"])
                exports.append((write, stem))
            except (OSError, SQLiteError, ValueError, TypeError, KeyError) as error:
                skipped.append(f"{path.name} · {error}")
        if not exports:
            QMessageBox.warning(self, "내보내기", "\n".join(skipped))
            return []

        written = []
        if len(targets) == 1:
            write, stem = exports[0]
            picker_options = QFileDialog.Option.DontConfirmOverwrite if is_work_file else QFileDialog.Option(0)
            name, _ = QFileDialog.getSaveFileName(self, "저장 위치", str(Path.home() / (stem + extension)),
                                                   f"내보내기 (*{extension})", options=picker_options)
            if not name:
                return []
            explicit_extension = name.lower().endswith(extension)
            output = Path(name if explicit_extension else name + extension)
            try:
                if explicit_extension:
                    write(output)
                    written.append(output)
                else:
                    written.append(export_batch_file(write, output.parent, Path(name).name, extension))
            except (OSError, SQLiteError, ValueError, TypeError, KeyError) as error:
                skipped.append(f"{output.name} · {error}")
        else:
            directory = QFileDialog.getExistingDirectory(self, "내보낼 폴더", str(Path.home()))
            if not directory:
                return []
            directory = Path(directory)
            for write, stem in exports:
                try:
                    written.append(export_batch_file(write, directory, stem, extension))
                except (OSError, SQLiteError, ValueError, TypeError, KeyError) as error:
                    skipped.append(f"{stem} · {error}")
        if skipped:
            QMessageBox.warning(self, "내보내기", f"{len(written)}개 파일 저장 · {len(skipped)}개 실패\n" + "\n".join(skipped))
        else:
            self.feedback(f"축어록 {len(written)}개 내보내기 완료")
        return written
