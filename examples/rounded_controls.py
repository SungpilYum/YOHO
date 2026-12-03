"""Inline title editing for the isolated YOHO design preview."""

from pathlib import Path
from sqlite3 import Error as SQLiteError

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QSizePolicy, QStackedWidget, QToolButton, QWidget


class EditableTitle(QStackedWidget):
    def __init__(self, pane):
        super().__init__()
        self.pane = pane
        self.heading = pane.editor_heading
        display = QWidget()
        layout = QHBoxLayout(display)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.heading.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.heading.setCursor(Qt.CursorShape.PointingHandCursor)
        self.heading.setToolTip("더블클릭하여 제목 변경")
        layout.addWidget(self.heading)
        self.pencil = QToolButton()
        self.pencil.setObjectName("titlePencil")
        self.pencil.setFixedSize(33, 33)
        self.pencil.setIconSize(QSize(16, 16))
        self.pencil.setToolTip("축어록 제목 변경")
        self.pencil.setAccessibleName("축어록 제목 변경")
        self.pencil.clicked.connect(self.begin)
        layout.addWidget(self.pencil)
        layout.addStretch()
        self.addWidget(display)
        self.input = QLineEdit()
        self.input.setObjectName("roundedTitleInput")
        self.input.setAccessibleName("축어록 제목")
        self.input.setMaxLength(120)
        self.input.returnPressed.connect(self.save)
        self.input.installEventFilter(self)
        self.addWidget(self.input)
        self.heading.installEventFilter(self)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def begin(self):
        if self.pane.workspace.path is not None:
            self.input.setText(self.heading.text())
            self.input.setPlaceholderText(Path(self.pane.doc.audio_path).stem or "축어록")
            self.setCurrentWidget(self.input)
            self.input.setFocus()
            self.input.selectAll()

    def save(self):
        work = self.pane.workspace
        if work.path is None:
            self.setCurrentIndex(0)
            return
        if not work.flush():
            return
        title = self.input.text().strip()
        summary = {"preview_title": title}
        try:
            saved_ns = work.store.save(work.path, None, work.capture_view(), summary)
        except (OSError, SQLiteError) as error:
            self.pane.show_error(str(error))
            return
        work.items[str(work.path)].update(summary, saved_ns=saved_ns)
        self.setCurrentIndex(0)
        self.pane.update_editor_header()
        self.pane.shell.schedule_library_refresh()

    def eventFilter(self, receiver, event):
        if receiver is self.heading and event.type() == QEvent.Type.MouseButtonDblClick:
            if event.button() == Qt.MouseButton.LeftButton:
                self.begin()
                return True
        if receiver is self.input and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.setCurrentIndex(0)
            self.pencil.setFocus()
            return True
        return super().eventFilter(receiver, event)
