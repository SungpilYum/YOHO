"""Explicit double-click restoration, without hover previews or tooltips."""
from PySide6.QtCore import QObject,QEvent,QTimer,Qt
from PySide6.QtWidgets import QToolButton
from .revisions import FIELDS,revision
from shiboken6 import isValid


class RevisionControls(QObject):
    def __init__(self,window):
        super().__init__(window);self.window=window;self.cell=None
        self.buttons={}
        viewport=window.table.viewport();viewport.setMouseTracking(True);viewport.installEventFilter(self)
        for source,label in [('ai','AI'),('user','')]:
            button=QToolButton(viewport);button.setText(label)
            if source=='user':button.setIcon(window._edited_icon)
            button.setFixedSize(27,24)
            button.setAccessibleName('AI 원문 복원' if source=='ai' else '사용자 수정본 복원')
            button.source=source;button.installEventFilter(self)
            button.hide();self.buttons[source]=button
        window.table.verticalScrollBar().valueChanged.connect(self.hide)
        window.table.horizontalScrollBar().valueChanged.connect(self.hide)
        window.table.horizontalHeader().sectionResized.connect(self.hide)
        window.table.verticalHeader().sectionResized.connect(self.hide)

    def hide(self,*args):
        if not isValid(self.window.table):return
        self.cell=None
        for button in self.buttons.values():button.hide()
        self.window.table.viewport().update()

    def show(self,row,col):
        if not self.window.doc or col not in FIELDS or not 0<=row<len(self.window.doc.segments):return self.hide()
        if self.window.table.columns.is_collapsed(col):return self.hide()
        if self.window.table.itemDelegate().editing_cell() is not None:return self.hide()
        segment=self.window.doc.segments[row]
        state=segment.versions.get(FIELDS[col])
        if not state or state.get('user') is None:return self.hide()
        self.cell=(segment.id,col)
        rect=self.window.table.visualItemRect(self.window.table.item(row,col))
        for offset,(source,button) in enumerate(self.buttons.items()):
            button.setEnabled(state.get(source) is not None)
            button.move(rect.left()+3,rect.top()+3+offset*25)
            button.show();button.raise_()

    def eventFilter(self,watched,event):
        if not isValid(self.window.table):return False
        if event.type()==QEvent.Type.ToolTip:return True
        if watched is self.window.table.viewport():
            if event.type()==QEvent.Type.MouseMove:
                index=self.window.table.indexAt(event.position().toPoint())
                self.show(index.row(),index.column())
            elif event.type()==QEvent.Type.Leave:
                QTimer.singleShot(50,self,lambda:self.hide() if not any(b.underMouse() for b in self.buttons.values()) else None)
        elif hasattr(watched,'source'):
            if event.type()==QEvent.Type.MouseButtonDblClick and event.button()==Qt.MouseButton.LeftButton:
                if self.cell:self.window.restore_revision(*self.cell,watched.source)
                self.hide();return True
        return False
