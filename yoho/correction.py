"""Spreadsheet-like correction, restricted to speaker/content/expression cells."""
from PySide6.QtCore import Qt, QEvent, QTimer, QPersistentModelIndex, QRectF
from shiboken6 import isValid
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QTextCursor, QTextOption
from PySide6.QtWidgets import (QTableWidget, QStyledItemDelegate, QAbstractItemDelegate,
    QPlainTextEdit, QComboBox, QApplication, QAbstractItemView, QHeaderView, QVBoxLayout, QWidget)

EDIT_COLUMNS = (2, 3, 4)


def navigation(event):
    if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier):
        return None
    backwards = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
    if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
        return (-1 if backwards else 1, 0)
    if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
        return (0, -1 if backwards or event.key() == Qt.Key.Key_Backtab else 1)
    return None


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

    def viewportEvent(self,event):
        if event.type()==QEvent.Type.ToolTip:return True
        return super().viewportEvent(event)

    def keyPressEvent(self, event):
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
            editor = QComboBox(parent)
            for speaker in self.window.correction_speakers():
                name = self.window.doc.speaker_names.get(speaker)
                editor.addItem(f"{speaker} · {name}" if name else speaker, speaker)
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
            editor.setStyleSheet(f"font-size:{self.window.transcript_font_size(2)}px")
        def destroyed():
            if self.active_editor is editor:
                self.active_editor = None
        editor.destroyed.connect(destroyed)
        if isinstance(editor,CorrectionTextEdit):
            editor.layout_callback=lambda:self.resize_text_editor(editor)
            editor.draft_callback=lambda:self.window.workspace.editor_changed(editor)
            editor.textChanged.connect(lambda:self.text_changed(editor))
            editor.cursorPositionChanged.connect(lambda *_:self.window.workspace.editor_changed(editor))
            editor.selectionChanged.connect(lambda:self.window.workspace.editor_changed(editor))
        else:
            editor.currentIndexChanged.connect(lambda _:self.window.workspace.editor_changed(editor))
        return editor

    def style_text_editor(self, editor, col):
        row=self.window.correction_row(getattr(editor,'segment_id',None))
        color=getattr(self.window.preferences,self.window.preferences.theme+'_ai')
        if row is not None:
            from .theme import revision_color
            color=revision_color(self.window.doc.segments[row],col,self.window.preferences).name()
            if hasattr(editor,'initial_value') and editor.text()!=editor.initial_value:color=getattr(self.window.preferences,self.window.preferences.theme+'_user')
        from .theme import theme_color
        background=theme_color(self.window.preferences,'base')
        padding = self.window.transcript_row_padding()
        editor.setStyleSheet(f'font-size:{self.window.transcript_font_size(col)}px;color:{color};padding:{padding}px 11px;border:1px solid #247C73;border-radius:3px;background:{background};')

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
        target = max(self.window.minimum_transcript_row_height(),
                     min(round(height) + 2 * padding + 6, max(140, self.window.table.viewport().height() - 8)))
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
        if value != editor.initial_value:
            self.window.commit_correction(editor.segment_id, editor.column, value)
            editor.initial_value = value
        if cursor is not None and isValid(editor):
            editor.setCursorPosition(cursor)
            if start>=0 and length>0:
                editor.setSelection(start+length,-length) if cursor==start else editor.setSelection(start,length)
        self.window.workspace.editor_changed(editor)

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
        if event.type() == QEvent.Type.Wheel and self.window.table.zoom_wheel(event):
            return True
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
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
                self.commitData.emit(editor)
                self.closeEditor.emit(editor, QAbstractItemDelegate.EndEditHint.NoHint)
                QTimer.singleShot(0, self.window, lambda: self.window.advance_correction(segment_id, col, *direction, anchor_y=anchor_y))
                return True
        return super().eventFilter(watched, event) if watched is editor else False
