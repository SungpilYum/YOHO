"""Inline client library and the two-position theme switch for the UI sample."""
import json
import math
import sys
from datetime import datetime
from pathlib import Path
from sqlite3 import Error as SQLiteError

from PySide6.QtCore import (
    QEvent, QMimeData, QPointF, QPropertyAnimation, QRectF, QSize, Qt, Property, Signal,
)
from PySide6.QtGui import QColor, QDrag, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QFrame, QHeaderView, QHBoxLayout, QLabel, QLineEdit,
    QSizePolicy, QStackedWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QWidget,
)

from .workbench_theme import PALETTES, icon


WORK_MIME = "application/x-yoho-preview-work"
ROLE = Qt.ItemDataRole.UserRole


def drag_contents(event):
    if not event.mimeData().hasFormat(WORK_MIME):
        return (), ()
    try:
        data = json.loads(bytes(event.mimeData().data(WORK_MIME)).decode("utf-8"))
        clients, works = data["clients"], data["works"]
        if isinstance(clients, list) and isinstance(works, list) and all(isinstance(value, str) for value in clients + works):
            return tuple(clients), tuple(Path(value) for value in works)
    except (ValueError, KeyError, TypeError, UnicodeError):
        pass
    return (), ()


class WorkTree(QTreeWidget):
    open_work = Signal(object)
    assign_work = Signal(object, object)
    context_requested = Signal(object, object, object)

    def __init__(self, *, clients):
        super().__init__()
        self.clients = clients
        columns = ("내담자 / 축어록", "축어록 수 / 저장 시간") if clients else ("축어록", "저장 시간", "오디오")
        self.setHeaderLabels(columns)
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(columns)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.setRootIsDecorated(clients)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(False)
        self.itemActivated.connect(self.activate_item)

    def activate_item(self, item, _column):
        path = item.data(0, ROLE + 1)
        if path:
            self.open_work.emit(Path(path))

    def keyPressEvent(self, event):
        if (sys.platform == "darwin" and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and self.state() != QAbstractItemView.State.EditingState):
            item = self.currentItem()
            if item is not None and item.data(0, ROLE + 1):
                self.activate_item(item, self.currentColumn())
                event.accept()
                return
        super().keyPressEvent(event)

    def add_client(self, key, name, count, colors):
        item = QTreeWidgetItem((name, f"{count}개 축어록"))
        item.setData(0, ROLE, key)
        item.setIcon(0, icon("people", colors))
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        item.setSizeHint(0, QSize(0, 42))
        self.addTopLevelItem(item)
        return item

    def add_work(self, path, meta, title, colors, parent=None, session=None):
        caption = f"{session}회기  ·  {title}.yoho" if session else f"{title}.yoho"
        missing = not Path(meta.get("audio_path", "")).is_file()
        saved = datetime.fromtimestamp(meta["saved_ns"] / 1e9).strftime("%m/%d %H:%M")
        columns = (caption, saved + ("  ·  오디오 미연결" if missing else "")) if self.clients else (
            caption, saved, "미연결" if missing else ""
        )
        item = QTreeWidgetItem(columns)
        item.setData(0, ROLE + 1, str(path))
        item.setIcon(0, icon("file", colors))
        item.setSizeHint(0, QSize(0, 42))
        if parent is not None:
            parent.addChild(item)
        else:
            self.addTopLevelItem(item)
        return item

    def startDrag(self, _actions):
        clients, works = self.selection()
        if not clients and not works:
            return
        mime = QMimeData()
        mime.setData(WORK_MIME, json.dumps({"clients": clients, "works": [str(path) for path in works]}).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        if self.currentItem():
            drag.setPixmap(self.currentItem().icon(0).pixmap(32, 32))
        drag.exec(Qt.DropAction.MoveAction)

    def selection(self):
        clients, works = [], []
        for item in self.selectedItems():
            if item.data(0, ROLE):
                clients.append(item.data(0, ROLE))
            elif item.data(0, ROLE + 1):
                works.append(Path(item.data(0, ROLE + 1)))
        return clients, works

    def contextMenuEvent(self, event):
        item = self.itemAt(event.pos())
        if item is None:
            return
        if not item.isSelected():
            self.setCurrentItem(item)
        clients, works = self.selection()
        if clients or works:
            self.context_requested.emit(event.globalPos(), clients, works)

    def target_client(self, event):
        item = self.itemAt(event.position().toPoint())
        if item is not None and item.parent() is not None:
            item = item.parent()
        return item if item is not None and item.data(0, ROLE) else None

    def dragEnterEvent(self, event):
        clients, works = drag_contents(event)
        if works and not clients:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        target = self.target_client(event)
        clients, works = drag_contents(event)
        if works and not clients and (target is not None or not self.clients):
            if target is not None and event.source() is not self:
                self.setCurrentItem(target)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        target = self.target_client(event)
        clients, works = drag_contents(event)
        if works and not clients and (target is not None or not self.clients):
            event.acceptProposedAction()
            self.assign_work.emit(works, target.data(0, ROLE) if target is not None else None)
        else:
            event.ignore()


class InlineNameEdit(QLineEdit):
    cancelled = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.cancelled.emit()
            return
        super().keyPressEvent(event)


class EditableTitle(QStackedWidget):
    def __init__(self, pane):
        super().__init__()
        self.pane = pane
        self.edit_path = None
        self.heading = pane.editor_heading
        self.heading.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.heading.installEventFilter(self)
        display = QWidget()
        layout = QHBoxLayout(display)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        layout.addWidget(self.heading)
        self.pencil = QToolButton()
        self.pencil.setObjectName('titlePencil')
        self.pencil.setFixedSize(28, 28)
        self.pencil.setIconSize(QSize(15, 15))
        self.pencil.setToolTip('축어록 제목 변경')
        self.pencil.setAccessibleName('축어록 제목 변경')
        self.pencil.clicked.connect(self.begin)
        layout.addWidget(self.pencil)
        layout.addStretch()
        self.addWidget(display)
        self.input = InlineNameEdit()
        self.input.setObjectName('transcriptTitleInput')
        self.input.setAccessibleName('축어록 제목')
        self.input.returnPressed.connect(self.save)
        self.input.cancelled.connect(self.cancel)
        self.addWidget(self.input)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.refresh()

    def refresh(self):
        path = self.pane.workspace.path
        if self.edit_path is not None and self.edit_path != path:
            self.cancel()
        self.pencil.setEnabled(path is not None)
        self.heading.setCursor(Qt.CursorShape.PointingHandCursor if path else Qt.CursorShape.ArrowCursor)
        self.heading.setToolTip('더블클릭하여 제목 변경' if path else '')

    def begin(self):
        workspace = self.pane.workspace
        if workspace.path is None:
            return
        self.edit_path = workspace.path
        self.input.setText(self.heading.text())
        self.input.setPlaceholderText(workspace.audio.stem if workspace.audio else '축어록')
        self.setCurrentWidget(self.input)
        self.input.setFocus()
        self.input.selectAll()

    def cancel(self):
        self.edit_path = None
        self.setCurrentIndex(0)

    def save(self):
        workspace = self.pane.workspace
        if self.edit_path is None or self.edit_path != workspace.path:
            self.cancel()
            return False
        title = self.input.text().strip()
        try:
            workspace.store.set_title(self.edit_path, title)
        except (OSError, SQLiteError, ValueError) as error:
            self.pane.show_error(str(error))
            return False
        workspace.items.setdefault(str(self.edit_path), {})['title'] = title
        self.cancel()
        self.pane.update_editor_header()
        self.pane.shell.schedule_library_refresh()
        return True

    def eventFilter(self, receiver, event):
        if (receiver is self.heading and event.type() == QEvent.Type.MouseButtonDblClick
                and event.button() == Qt.MouseButton.LeftButton and self.pencil.isEnabled()):
            self.begin()
            return True
        return super().eventFilter(receiver, event)


class TrashTarget(QFrame):
    discarded = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.setObjectName("previewTrash")
        self.setAcceptDrops(True)
        self.setAccessibleName("휴지통")
        self.setToolTip("축어록이나 내담자를 이곳에 놓으세요")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(15, 7, 15, 7)
        self.mark = QLabel()
        layout.addWidget(self.mark)
        layout.addWidget(QLabel("휴지통"))

    def highlight(self, value):
        self.setProperty("dragging", value)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def update_icon(self, colors):
        self.mark.setPixmap(icon("trash", colors).pixmap(19, 19))

    def dragEnterEvent(self, event):
        clients, works = drag_contents(event)
        if clients or works:
            event.acceptProposedAction()
            self.highlight(True)

    def dragLeaveEvent(self, event):
        self.highlight(False)

    def dropEvent(self, event):
        clients, works = drag_contents(event)
        self.highlight(False)
        if clients or works:
            event.acceptProposedAction()
            self.discarded.emit(clients, works)


class ThemeSwitch(QAbstractButton):
    def __init__(self, mode):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(mode == "light")
        self.setFixedSize(76, 35)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("라이트·다크 테마 전환")
        self.setToolTip("왼쪽 달 · 다크 모드 / 오른쪽 해 · 라이트 모드")
        self.colors = PALETTES[mode]
        self._position = float(self.isChecked())
        self._side = None
        self.animator = QPropertyAnimation(self, b"position")
        self.animator.setDuration(135)
        self.toggled.connect(self.move_knob)

    def move_knob(self, light):
        self.animator.stop()
        self.animator.setStartValue(self._position)
        self.animator.setEndValue(float(light))
        self.animator.start()

    @Property(float)
    def position(self):
        return self._position

    @position.setter
    def position(self, value):
        self._position = value
        self.update()

    def mouseReleaseEvent(self, event):
        self._side = event.position().x() >= self.width() / 2
        try:
            super().mouseReleaseEvent(event)
        finally:
            self._side = None

    def nextCheckState(self):
        self.setChecked(not self.isChecked() if self._side is None else self._side)

    def paintEvent(self, _event):
        colors = self.colors
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(colors["focus"] if self.hasFocus() else colors["line"]), 1))
        painter.setBrush(QColor(colors["surface"]))
        painter.drawRoundedRect(QRectF(1, 1, 74, 33), 16, 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colors["selected"]))
        painter.drawRoundedRect(QRectF(4 + 34 * self._position, 4, 34, 27), 13, 13)
        moon, bite = QPainterPath(), QPainterPath()
        moon.addEllipse(QRectF(14, 11, 14, 14))
        bite.addEllipse(QRectF(19, 8, 13, 13))
        painter.fillPath(moon.subtracted(bite), QColor(colors["icon2"] if not self.isChecked() else colors["muted"]))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(colors["icon"] if self.isChecked() else colors["muted"]), 1.4))
        painter.drawEllipse(QPointF(55, 17.5), 3.7, 3.7)
        for index in range(8):
            angle = index * math.pi / 4
            x, y = math.cos(angle), math.sin(angle)
            painter.drawLine(QPointF(55 + 6*x, 17.5 + 6*y), QPointF(55 + 8*x, 17.5 + 8*y))
        painter.end()
