"""Hover previews are transient; only double-click changes the active saved alternative."""
from html import escape
from PySide6.QtCore import QObject,QEvent,QTimer,Qt
from PySide6.QtWidgets import QToolButton,QToolTip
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
            button.setFixedSize(27,24);button.setToolTip('마우스를 올려 임시 보기 · 두 번 클릭해 이 버전으로 복원')
            button.source=source;button.installEventFilter(self)
            button.hide();self.buttons[source]=button
        window.revision_preview=None
        window.table.verticalScrollBar().valueChanged.connect(self.hide)
        window.table.horizontalScrollBar().valueChanged.connect(self.hide)
        window.table.horizontalHeader().sectionResized.connect(self.hide)
        window.table.verticalHeader().sectionResized.connect(self.hide)

    def hide(self,*args):
        if not isValid(self.window.table):return
        self.window.revision_preview=None;self.cell=None
        for button in self.buttons.values():button.hide()
        self.window.table.viewport().update();QToolTip.hideText()

    def show(self,row,col):
        if not self.window.doc or col not in FIELDS or not 0<=row<len(self.window.doc.segments):return self.hide()
        if self.window.table.itemDelegate().editing_cell() is not None:return self.hide()
        segment=self.window.doc.segments[row]
        state=segment.versions.get(FIELDS[col])
        if not state or state.get('user') is None:return self.hide()
        if self.cell!=(segment.id,col):self.window.revision_preview=None
        self.cell=(segment.id,col)
        rect=self.window.table.visualItemRect(self.window.table.item(row,col))
        for offset,(source,button) in enumerate(self.buttons.items()):
            button.setEnabled(state.get(source) is not None)
            button.move(rect.right()-29,rect.top()+2) if source=='ai' else button.move(
                rect.right()-29 if col==2 else rect.left()+9,rect.center().y()-12)
            button.show();button.raise_()

    def preview(self,source):
        if self.cell is None:return
        row=self.window.correction_row(self.cell[0])
        if row is None:return self.hide()
        state=self.window.doc.segments[row].versions[FIELDS[self.cell[1]]]
        value=state.get(source)
        if value is None:return
        self.window.revision_preview=(*self.cell,source)
        self.window.table.viewport().update()
        button=self.buttons[source]
        QToolTip.showText(button.mapToGlobal(button.rect().bottomLeft()),
            '<b>'+('AI 결과' if source=='ai' else '사용자 수정본')+'</b><br>'+escape(value).replace('\n','<br>'),button)

    def eventFilter(self,watched,event):
        if not isValid(self.window.table):return False
        if watched is self.window.table.viewport():
            if event.type()==QEvent.Type.MouseMove:
                index=self.window.table.indexAt(event.position().toPoint())
                self.show(index.row(),index.column())
            elif event.type()==QEvent.Type.Leave:
                QTimer.singleShot(50,self,lambda:self.hide() if not any(b.underMouse() for b in self.buttons.values()) else None)
        elif hasattr(watched,'source'):
            if event.type()==QEvent.Type.Enter:self.preview(watched.source)
            elif event.type()==QEvent.Type.Leave:
                self.window.revision_preview=None;self.window.table.viewport().update();QToolTip.hideText()
            elif event.type()==QEvent.Type.MouseButtonDblClick:
                if self.cell:self.window.restore_revision(*self.cell,watched.source)
                self.hide();return True
        return False
