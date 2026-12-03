"""Single-click revision buttons for edited cells in the visible viewport."""
from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtWidgets import QToolButton
from shiboken6 import isValid

from .revisions import FIELDS, visible_revision


class RevisionControls(QObject):
    def __init__(self, window):
        super().__init__(window.table)
        self.window = window
        self.table = window.table
        self.viewport = self.table.viewport()
        self.visible = {}
        self.available = []
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.viewport.installEventFilter(self)
        for header in (self.table.horizontalHeader(), self.table.verticalHeader()):
            header.sectionResized.connect(self.schedule)
            header.sectionMoved.connect(self.schedule)
        for bar in (self.table.horizontalScrollBar(), self.table.verticalScrollBar()):
            bar.valueChanged.connect(self.schedule)
        model = self.table.model()
        for signal in (model.dataChanged, model.rowsInserted, model.rowsRemoved, model.modelReset, model.layoutChanged):
            signal.connect(self.schedule)

    def schedule(self, *_args):
        if isValid(self.timer) and not self.timer.isActive():
            self.timer.start(0)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide):
            self.schedule()
        return False

    def make_buttons(self):
        buttons = {}
        for source, text, name in (('ai', 'AI', 'AI 원문 복원'), ('user', '', '사용자 수정본 복원')):
            button = QToolButton(self.viewport)
            button.setText(text)
            button.setAccessibleName(name)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if source == 'user':
                button.setIcon(self.window._edited_icon)
            button.clicked.connect(lambda _checked, button=button, source=source: self.restore(button, source))
            buttons[source] = button
        return buttons

    def restore(self, button, source):
        cell = button.revision_cell
        if self.visible.get(cell, {}).get(source) is button:
            self.window.restore_revision(*cell, source)

    def refresh(self):
        if not isValid(self.table) or not isValid(self.viewport):
            return
        targets = {}
        doc = self.window.doc
        first = self.table.rowAt(0)
        if doc and first >= 0 and self.viewport.isVisible():
            last = self.table.rowAt(self.viewport.height() - 1)
            if last < 0:
                last = self.table.rowCount() - 1
            editing = self.table.itemDelegate().editing_cell()
            clip = self.viewport.rect()
            model = self.table.model()
            for row in range(first, min(last + 1, len(doc.segments))):
                segment = doc.segments[row]
                for col in FIELDS:
                    if editing == (row, col) or self.table.columns.is_collapsed(col):
                        continue
                    state = visible_revision(segment, col)
                    if state is None:
                        continue
                    rect = self.table.visualRect(model.index(row, col))
                    if rect.width() >= 34 and clip.intersects(rect):
                        targets[(segment.id, col)] = (rect, state)

        for cell in self.visible.keys() - targets.keys():
            pair = self.visible.pop(cell)
            for button in pair.values():
                button.hide()
            self.available.append(pair)
        for cell, (rect, state) in targets.items():
            pair = self.visible.get(cell)
            if pair is None:
                pair = self.available.pop() if self.available else self.make_buttons()
                self.visible[cell] = pair
            for offset, (source, button) in enumerate(pair.items()):
                button.revision_cell = cell
                button.setEnabled(state.get(source) is not None)
                height = self.window.revision_button_height()
                button.setFixedSize(27, height)
                button.move(rect.left() + 3, rect.top() + 3 + offset * (height + 1))
                button.show()
