"""Spreadsheet-like correction, restricted to speaker/content/expression cells."""
from PySide6.QtCore import Qt, QEvent, QTimer, QPersistentModelIndex, QRectF
from shiboken6 import isValid
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QTextCursor, QTextOption
from PySide6.QtWidgets import (QTableWidget, QStyledItemDelegate, QStyleOptionViewItem, QAbstractItemDelegate,
    QPlainTextEdit, QComboBox, QApplication, QAbstractItemView, QHeaderView, QVBoxLayout, QWidget)

EDIT_COLUMNS = (2, 3, 4)
ALT_SHIFT = Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier
CTRL_SHIFT = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
ROW_SHORTCUTS = {
    'insert_above': ('Alt+Shift+Up', ALT_SHIFT, Qt.Key.Key_Up),
    'insert_below': ('Alt+Shift+Down', ALT_SHIFT, Qt.Key.Key_Down),
    'merge_above': ('Alt+Up', Qt.KeyboardModifier.AltModifier, Qt.Key.Key_Up),
    'merge_below': ('Alt+Down', Qt.KeyboardModifier.AltModifier, Qt.Key.Key_Down),
    'merge_selected': ('Ctrl+Shift+M', CTRL_SHIFT, Qt.Key.Key_M),
    'delete': ('Ctrl+Shift+Delete', CTRL_SHIFT, Qt.Key.Key_Delete),
}


def row_shortcut(event):
    pressed, flags = event.key(), event.modifiers()
    if pressed == Qt.Key.Key_Enter:
        pressed = Qt.Key.Key_Return
        flags &= ~Qt.KeyboardModifier.KeypadModifier
    for action, (_, modifiers, key) in ROW_SHORTCUTS.items():
        if flags == modifiers and pressed == key:
            return action


def correction_replay(event):
    if event.modifiers() == Qt.KeyboardModifier.ControlModifier:
        if event.key() in (Qt.Key.Key_Z, Qt.Key.Key_Y):
            return event.key() == Qt.Key.Key_Y
    return None


def navigation(event):
    if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier):
        return None
    backwards = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
    if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        return (-1 if backwards else 1, 0)
    if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
        return (0, -1 if backwards or event.key() == Qt.Key.Key_Backtab else 1)
    return None


def speaker_digit(event):
    if event.modifiers() not in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier):
        return None
    if Qt.Key.Key_0 <= event.key() <= Qt.Key.Key_9:
        return str(event.key() - Qt.Key.Key_0)


def speaker_shortcut(event):
    modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
    # Qt reports Command as ControlModifier on macOS.
    if modifiers == Qt.KeyboardModifier.ControlModifier and Qt.Key.Key_1 <= event.key() <= Qt.Key.Key_9:
        return event.key() - Qt.Key.Key_0


class CorrectionTextEdit(QPlainTextEdit):
    composing = False
    preedit_text = ''

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setTabChangesFocus(False)
        self.layout_anchor_y = None
        self.layout_position_y = None

    # Keep saved UTF-16 cursor/selection positions compatible with earlier work files.
    def text(self):return self.toPlainText()
    def setText(self, value):self.setPlainText(value)
    def cursorPosition(self):return self.textCursor().position()
    def setCursorPosition(self, value):
        cursor=self.textCursor();cursor.setPosition(max(0,min(value,self.document().characterCount()-1)))
        self.setTextCursor(cursor)
    def selectionStart(self):
        cursor=self.textCursor()
        return cursor.selectionStart() if cursor.hasSelection() else -1
    def selectedText(self):return self.textCursor().selectedText().replace('\u2029','\n')
    def setSelection(self, start, length):
        cursor=self.textCursor();limit=self.document().characterCount()-1
        cursor.setPosition(max(0,min(start,limit)))
        cursor.setPosition(max(0,min(start+length,limit)),QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        callback=getattr(self,'layout_callback',None)
        if callback:QTimer.singleShot(0,self,callback)

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        self.preedit_text = event.preeditString()
        super().inputMethodEvent(event)
        callback=getattr(self,'draft_callback',None)
        if callback is not None:callback()

    def contextMenuEvent(self, event):
        callback = getattr(self, 'row_menu_callback', None)
        if callback is None:
            super().contextMenuEvent(event)
            return
        menu = self.createStandardContextMenu(event.pos())
        callback(menu)
        self.row_menu_open = True
        try:
            menu.exec(event.globalPos())
        finally:
            self.row_menu_open = False
            if isValid(menu):
                menu.deleteLater()
        event.accept()


class CorrectionHeader(QHeaderView):
    def __init__(self, table):
        super().__init__(Qt.Orientation.Horizontal, table)
        self.table = table

    def paintSection(self, painter, rect, column):
        controls = getattr(self.table, "columns", None)
        if controls is None or not controls.is_collapsed(column):
            super().paintSection(painter, rect, column)
            return
        colors = getattr(self.table.window, "colors", {})
        shade = colors.get("hiddenColumnHeader") or self.palette().alternateBase().color()
        painter.save()
        painter.fillRect(rect, QColor(shade))
        painter.setPen(QColor(colors.get("line") or self.palette().mid().color()))
        painter.drawLine(rect.topRight(), rect.bottomRight())
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        painter.restore()


class TranscriptOutline(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_colors(self, background, stroke):
        self.background = QColor(background)
        self.stroke = QColor(stroke)
        self.update()

    def paintEvent(self, _event):
        bounds = QRectF(self.rect())
        outline = QPainterPath()
        outline.addRoundedRect(bounds.adjusted(.5, .5, -.5, -.5), 12, 12)
        outside = QPainterPath()
        outside.addRect(bounds)
        outside.addPath(outline)
        # Native table children paint rectangular backgrounds. Finish the shared
        # edge above them without clipping the outline or intercepting input.
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillPath(outside, self.background)
            painter.setPen(QPen(self.stroke, 1))
            painter.drawPath(outline)


class TranscriptFrame(QWidget):
    def __init__(self, table, colors):
        super().__init__()
        table.setObjectName("workbenchTranscript")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.addWidget(table)
        self.outline = TranscriptOutline(self)
        self.set_colors(colors)

    def set_colors(self, colors):
        self.outline.set_colors(colors["window"], colors["tableBorder"])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.outline.setGeometry(self.rect())


class CorrectionTable(QTableWidget):
    def __init__(self, window):
        super().__init__(0, 5)
        self.window = window
        self.setHorizontalHeader(CorrectionHeader(self))
        self.setTabKeyNavigation(False)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._zoom_delta = 0

    def capture_anchor(self):
        row = self.currentRow()
        if self.window.doc and 0 <= row < len(self.window.doc.segments):
            return self.window.doc.segments[row].id, self.rowViewportPosition(row)

    def restore_anchor(self, anchor):
        if anchor is None:
            return
        segment_id, y = anchor
        row = self.window.correction_row(segment_id)
        if row is None:
            return
        # Pixel scrolling accommodates different heights and clamps at either end.
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + self.rowViewportPosition(row) - y)

    def zoom_wheel(self, event):
        if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        delta = event.angleDelta().y() or event.pixelDelta().y()
        self._zoom_delta += delta
        if abs(self._zoom_delta) >= 120 or (event.angleDelta().isNull() and delta):
            steps = int(self._zoom_delta / 120) if not event.angleDelta().isNull() else (1 if delta > 0 else -1)
            self._zoom_delta = self._zoom_delta % 120 if self._zoom_delta >= 0 else -((-self._zoom_delta) % 120)
            self.window.zoom_transcript(steps)
        event.accept()
        return True

    def wheelEvent(self, event):
        if not self.zoom_wheel(event):
            super().wheelEvent(event)

    def keyPressEvent(self, event):
        if action := row_shortcut(event):
            if not event.isAutoRepeat():
                if action == 'delete' and len(self.selectionModel().selectedRows()) > 1:
                    action = 'delete_selected'
                self.window.perform_row_action(action, self.currentRow())
            event.accept()
            return
        redo = correction_replay(event)
        if redo is not None and self.window.replay_correction(redo):
            event.accept()
            return
        if self.currentColumn() == 3 and self.currentRow() >= 0 and (number := speaker_shortcut(event)):
            if not event.isAutoRepeat():
                segment = self.window.doc.segments[self.currentRow()]
                self.itemDelegate().stage_speaker_number(segment.id, number)
            event.accept()
            return
        if self.currentColumn() == 2 and self.rowCount() and (digit := speaker_digit(event)) is not None:
            delegate = self.itemDelegate()
            segment = self.window.doc.segments[self.currentRow()]
            self.window.begin_correction(segment.id, 2)
            if isinstance(delegate.active_editor, QComboBox):
                delegate.select_speaker_number(delegate.active_editor, digit)
                event.accept()
                return
        direction = navigation(event)
        if direction and self.rowCount():
            self.move_correction(*direction)
            event.accept()
        else:
            super().keyPressEvent(event)

    def focusNextPrevChild(self, next):
        if self.hasFocus() and self.rowCount():
            self.move_correction(0, 1 if next else -1)
            return True
        return super().focusNextPrevChild(next)

    def move_correction(self, rows, columns):
        row = max(0, self.currentRow())
        col = self.currentColumn()
        if col not in EDIT_COLUMNS:
            self.window.begin_correction(self.window.doc.segments[row].id, 3, play=True)
        else:
            self.window.advance_correction(self.window.doc.segments[row].id, col, rows, columns)


class CorrectionDelegate(QStyledItemDelegate):
    def __init__(self, window):
        super().__init__(window.table)
        self.window = window
        self.active_editor = None

    def createEditor(self, parent, option, index):
        if index.column() not in EDIT_COLUMNS:
            return None
        if index.column() == 2:
            from .theme import speaker_style

            editor = QComboBox(parent)
            editor.speaker_digits = ''
            editor.setToolTip('숫자키 1=A, 2=B, 3=C… · Enter로 확정')
            for speaker in self.window.correction_speakers():
                editor.addItem(self.window.display_speaker_label(speaker), speaker)
                editor.setItemData(editor.count() - 1, QColor(speaker_style(speaker, self.window.preferences)[1]),
                                   Qt.ItemDataRole.ForegroundRole)
            editor.popup_view = editor.view()
            editor.popup_viewport = editor.popup_view.viewport()
            for view in (editor.popup_view, editor.popup_viewport):
                view.correction_owner = editor
                view.installEventFilter(self)
        else:
            editor = CorrectionTextEdit(parent)
            self.style_text_editor(editor,index.column())
            editor.viewport().correction_owner=editor
            editor.viewport().installEventFilter(self)
        editor.segment_id = self.window.doc.segments[index.row()].id
        editor.model_index = QPersistentModelIndex(index)
        editor.column = index.column()
        editor.finishing = False
        editor.cancelled = False
        self.active_editor = editor
        if hasattr(self.window, 'revision_controls'):
            self.window.revision_controls.schedule()
        if isinstance(editor,QComboBox):
            self.style_speaker_editor(editor)
            editor.currentIndexChanged.connect(lambda _: self.style_speaker_editor(editor))
        def destroyed():
            if self.active_editor is editor:
                self.active_editor = None
        editor.destroyed.connect(destroyed)
        if isinstance(editor,CorrectionTextEdit):
            editor.layout_callback=lambda:self.resize_text_editor(editor)
            editor.draft_callback=lambda:self.window.workspace.editor_changed(editor)
            editor.row_menu_callback = lambda menu: self.window.add_text_row_actions(menu, editor.segment_id)
            editor.textChanged.connect(lambda:self.text_changed(editor))
            editor.cursorPositionChanged.connect(lambda *_:self.window.workspace.editor_changed(editor))
            editor.selectionChanged.connect(lambda:self.window.workspace.editor_changed(editor))
        else:
            editor.currentIndexChanged.connect(lambda _:self.window.workspace.editor_changed(editor))
        return editor

    def style_speaker_editor(self, editor):
        from .theme import speaker_style
        color = speaker_style(editor.currentData() or '', self.window.preferences)[1]
        editor.setStyleSheet(f"QComboBox {{font-size:{self.window.transcript_font_size(2)}px;color:{color};}}")

    def row_surface(self):
        from .theme import theme_color

        return theme_color(self.window.preferences, 'base')

    def row_background(self, segment, *, playing=False):
        from .theme import transcript_background

        return transcript_background(segment, self.window.preferences, playing=playing, neutral=self.row_surface())

    def style_text_editor(self, editor, col):
        row=self.window.correction_row(getattr(editor,'segment_id',None))
        color=getattr(self.window.preferences,self.window.preferences.theme+'_ai')
        if row is not None:
            from .theme import revision_color
            color=revision_color(self.window.doc.segments[row],col,self.window.preferences).name()
            if hasattr(editor,'initial_value') and editor.text()!=editor.initial_value:color=getattr(self.window.preferences,self.window.preferences.theme+'_user')
        background = (self.row_background(self.window.doc.segments[row], playing=row == self.window._playing_row).name()
                      if row is not None else self.row_surface())
        padding = self.window.transcript_row_padding()
        family_style = ''
        if col == 3 and self.window.preferences.dialogue_font:
            family = self.window.preferences.dialogue_font.replace('\\', '\\\\').replace('"', '\\"')
            family_style = f'font-family:"{family}";'
        editor.setStyleSheet(f'{family_style}font-size:{self.window.transcript_font_size(col)}px;color:{color};padding:{padding}px 11px;border:1px solid #247C73;border-radius:3px;background:{background};')

    def text_changed(self, editor):
        self.style_text_editor(editor,editor.column)
        self.window.workspace.editor_changed(editor)
        self.resize_text_editor(editor)

    def resize_text_editor(self, editor):
        if not isValid(editor) or editor.finishing or not editor.model_index.isValid():return
        row=editor.model_index.row()
        block=editor.document().begin();height=0
        layout=editor.document().documentLayout()
        while block.isValid():
            height+=layout.blockBoundingRect(block).height();block=block.next()
        padding = self.window.transcript_row_padding()
        table = self.window.table
        option = QStyleOptionViewItem()
        option.initFrom(table)
        sibling_height = max((self.sizeHint(option, table.model().index(row, column)).height()
                              for column in range(table.columnCount())
                              if column != editor.column and not table.isColumnHidden(column)), default=0)
        # When a draft exceeds the whole viewport its own scroll bar follows the caret.
        draft_height = min(round(height) + 2 * padding + 4, max(140, table.viewport().height() - 8))
        target = max(self.window.minimum_transcript_row_height(), sibling_height, draft_height)
        if self.window.table.rowHeight(row)!=target:
            table = self.window.table
            anchor = table.capture_anchor()
            editing_row = anchor is not None and anchor[0] == editor.segment_id
            if editing_row and anchor[1] != editor.layout_position_y:
                editor.layout_anchor_y = anchor[1]
            table.setRowHeight(row, target)
            if editing_row:
                y = max(0, min(editor.layout_anchor_y, table.viewport().height() - target))
                anchor = (editor.segment_id, y)
            table.restore_anchor(anchor)
            if editing_row:
                editor.layout_position_y = table.rowViewportPosition(row)
        editor.ensureCursorVisible()

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)

    def destroyEditor(self, editor, index):
        row=self.window.correction_row(editor.segment_id)
        editor.finishing=True
        super().destroyEditor(editor,index)
        if row is not None:
            self.window.table.resizeRowToContents(row)
            if getattr(editor, 'pending_speaker', None):
                self.window.table.viewport().update()
        if hasattr(self.window, 'revision_controls'):
            self.window.revision_controls.schedule()

    def setEditorData(self, editor, index):
        row = self.window.correction_row(editor.segment_id)
        if row is None:
            return
        if isinstance(editor, QComboBox):
            value = self.window.doc.segments[row].speaker
            editor.setCurrentIndex(editor.findData(value))
        else:
            value = str(index.data(Qt.ItemDataRole.EditRole) or '')
            editor.setText(value)
            editor.selectAll()
        editor.initial_value = value
        if isinstance(editor,CorrectionTextEdit):self.style_text_editor(editor,index.column())
        self.window.workspace.editor_changed(editor)

    def setModelData(self, editor, model, index):
        value = editor.currentData() if isinstance(editor, QComboBox) else editor.text()
        cursor=editor.cursorPosition() if isinstance(editor,CorrectionTextEdit) else None
        start=editor.selectionStart() if isinstance(editor,CorrectionTextEdit) else -1
        length=len(editor.selectedText().encode('utf-16-le'))//2 if isinstance(editor,CorrectionTextEdit) else 0
        pending = getattr(editor, 'pending_speaker', None)
        if value != editor.initial_value or pending:
            before = None if editor.finishing else self.snapshot(editor)
            if value != editor.initial_value:
                self.window.commit_correction(editor.segment_id, editor.column, value)
                editor.initial_value = value
            if pending:
                self.window.commit_correction(editor.segment_id, 2, pending)
                editor.pending_speaker = None
                self.window.table.viewport().update()
            if before is not None:
                self.window.record_correction(editor.segment_id, editor.column, before, (0, 0),
                                              self.window.table.rowViewportPosition(index.row()))
        if cursor is not None and isValid(editor):
            editor.setCursorPosition(cursor)
            if start>=0 and length>0:
                editor.setSelection(start+length,-length) if cursor==start else editor.setSelection(start,length)
        self.window.workspace.editor_changed(editor)

    def snapshot(self, editor):
        columns = (editor.column, 2) if getattr(editor, 'pending_speaker', None) else (editor.column,)
        return {str(col): self.window.correction_state(editor.segment_id, col) for col in columns}

    def pending_speaker(self, segment_id):
        editor = self.active_editor
        if editor is not None and isValid(editor) and editor.segment_id == segment_id:
            return getattr(editor, 'pending_speaker', None)
        return None

    def stage_speaker(self, segment_id, speaker):
        self.window.begin_correction(segment_id, 3)
        editor = self.active_editor
        if isinstance(editor, CorrectionTextEdit) and isValid(editor) and editor.column == 3 and editor.segment_id == segment_id:
            editor.pending_speaker = speaker
            self.window.table.viewport().update()
            return True
        return False

    def stage_speaker_number(self, segment_id, number):
        from .diarization import speaker_label

        speaker = speaker_label(number - 1)
        if speaker in self.window.correction_speakers():
            self.stage_speaker(segment_id, speaker)

    def commit_active(self):
        editor = self.active_editor
        if editor is not None and isValid(editor) and not editor.finishing and self.window.table.state() == QAbstractItemView.State.EditingState:
            QApplication.inputMethod().commit()
            self.commitData.emit(editor)

    def editing_cell(self):
        editor = self.active_editor
        if editor is not None and isValid(editor) and self.window.table.state() == QAbstractItemView.State.EditingState:
            return editor.model_index.row(), editor.model_index.column()
        return None

    def close_active(self):
        editor = self.active_editor
        if editor is not None and isValid(editor) and not editor.finishing and self.window.table.state() == QAbstractItemView.State.EditingState:
            editor.finishing = True
            self.closeEditor.emit(editor, QAbstractItemDelegate.EndEditHint.NoHint)

    def select_speaker_number(self, editor, digit):
        from .diarization import speaker_label

        digits = editor.speaker_digits + digit
        if int(digits) > 50:
            digits = digit
        number = int(digits)
        if not number:
            return
        editor.speaker_digits = digits
        speaker = speaker_label(number - 1)
        index = editor.findData(speaker)
        if index < 0:
            editor.addItem(speaker, speaker)
            index = editor.count() - 1
        editor.setCurrentIndex(index)
        editor.view().setCurrentIndex(editor.model().index(index, 0))

    def eventFilter(self, watched, event):
        editor = getattr(watched, 'correction_owner', watched)
        active = self.active_editor
        if active is not None and not isValid(active):
            self.active_editor = active = None
        if not hasattr(editor, 'segment_id') and isinstance(active, QComboBox):
            if watched in (active.view(), active.view().viewport()):
                editor = active
        if not hasattr(editor, 'segment_id') or not isValid(editor):
            return False
        if getattr(editor, 'finishing', False):
            return False
        if event.type() == QEvent.Type.FocusOut and getattr(editor, 'row_menu_open', False):
            return False
        if event.type() == QEvent.Type.Wheel and self.window.table.zoom_wheel(event):
            return True
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            if isinstance(editor, CorrectionTextEdit) and editor.column == 3 and (number := speaker_shortcut(event)):
                if not editor.composing:
                    event.accept()
                    if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
                        self.stage_speaker_number(editor.segment_id, number)
                    return True
            if action := row_shortcut(event):
                event.accept()
                if (event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat()
                        and not getattr(editor, 'composing', False)):
                    self.window.perform_row_action(action, self.window.correction_row(editor.segment_id))
                return True
            if isinstance(editor, QComboBox):
                digit = speaker_digit(event)
                if digit is not None:
                    event.accept()
                    if event.type() == QEvent.Type.KeyPress:
                        self.select_speaker_number(editor, digit)
                    return True
                if event.type() == QEvent.Type.KeyPress:
                    editor.speaker_digits = ''
            redo = correction_replay(event)
            native = isinstance(editor, CorrectionTextEdit) and redo is not None and (
                editor.document().isRedoAvailable() if redo else editor.document().isUndoAvailable())
            if redo is False and not native and getattr(editor, 'pending_speaker', None) and not editor.composing:
                event.accept()
                if event.type() == QEvent.Type.KeyPress:
                    editor.pending_speaker = None
                    self.window.table.viewport().update()
                return True
            if redo is not None and not native and not getattr(editor, 'composing', False):
                if self.window.can_replay_correction(redo):
                    event.accept()
                    if event.type() == QEvent.Type.KeyPress:
                        self.window.replay_correction(redo)
                    return True
            if isinstance(editor,CorrectionTextEdit) and event.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter) and event.modifiers()==Qt.KeyboardModifier.ControlModifier:
                event.accept()
                if event.type()==QEvent.Type.KeyPress:
                    QApplication.inputMethod().commit()
                    editor.insertPlainText('\n')
                return True
            if event.type()==QEvent.Type.KeyPress and event.key()==Qt.Key.Key_Escape and not getattr(editor,'composing',False):
                self.window.workspace.editor_cancelled(editor)
            if getattr(editor, 'composing', False):
                if navigation(event):
                    event.accept()
                    if event.type() == QEvent.Type.KeyPress:
                        QApplication.inputMethod().commit()
                    return True  # Confirm composition; never discard preedit text by closing.
                return False
            direction = navigation(event)
            if direction:
                event.accept()
                if event.type() == QEvent.Type.ShortcutOverride:
                    return True
                anchor_y = self.window.table.rowViewportPosition(editor.model_index.row())
                editor.finishing = True
                if watched is not editor and isinstance(editor,QComboBox):
                    current = editor.view().currentIndex()
                    if current.isValid():
                        editor.setCurrentIndex(current.row())
                    editor.hidePopup()
                segment_id, col = editor.segment_id, editor.column
                before = self.snapshot(editor)
                self.commitData.emit(editor)
                if direction == (1, 0):
                    self.window.acknowledge_review(segment_id)
                self.window.record_correction(segment_id, col, before, direction, anchor_y)
                self.closeEditor.emit(editor, QAbstractItemDelegate.EndEditHint.NoHint)
                QTimer.singleShot(0, self.window, lambda: self.window.advance_correction(segment_id, col, *direction, anchor_y=anchor_y))
                return True
        return super().eventFilter(watched, event) if watched is editor else False
