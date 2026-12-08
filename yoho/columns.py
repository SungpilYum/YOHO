"""Collapsed columns retain a narrow header that can be right-clicked to restore."""
from PySide6.QtCore import QObject,Qt,QEvent
from PySide6.QtWidgets import QHeaderView,QMenu


class ColumnControls(QObject):
    def __init__(self,table):
        super().__init__(table);self.table=table;self.collapsed={}
        header=table.horizontalHeader();header.setMinimumSectionSize(16)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self.menu)
        header.viewport().installEventFilter(self)

    def is_collapsed(self,col):return col in self.collapsed

    def set_collapsed(self,col,hide):
        if not 0<=col<self.table.columnCount() or hide==self.is_collapsed(col):return
        delegate=self.table.itemDelegate()
        delegate.commit_active();delegate.close_active()
        anchor=self.table.capture_anchor();header=self.table.horizontalHeader()
        item=self.table.horizontalHeaderItem(col)
        if hide:
            self.collapsed[col]=(header.sectionResizeMode(col),header.sectionSize(col),item.text())
            header.setSectionResizeMode(col,QHeaderView.ResizeMode.Fixed)
            item.setText('');header.resizeSection(col,16)
        else:
            mode,width,title=self.collapsed.pop(col)
            item.setText(title);header.setSectionResizeMode(col,mode);header.resizeSection(col,width)
        self.table.resizeRowsToContents();self.table.restore_anchor(anchor)
        header.viewport().update()
        self.table.viewport().update()
        if hasattr(self.table.window, 'revision_controls'):
            self.table.window.revision_controls.schedule()

    def create_menu(self,col):
        menu=QMenu(self.table)
        if 0<=col<self.table.columnCount():
            hidden=self.is_collapsed(col)
            title=self.collapsed[col][2] if hidden else self.table.horizontalHeaderItem(col).text()
            action=menu.addAction(f'{title} 열 '+('숨기기 취소' if hidden else '숨기기'))
            action.triggered.connect(lambda:self.set_collapsed(col,not hidden))
        if self.table.isColumnHidden(4) and hasattr(self.table.window, 'show_nonverbal_column'):
            menu.addAction('비언어 열 표시', self.table.window.show_nonverbal_column)
        if self.collapsed:
            action=menu.addAction('모든 열 숨기기 취소')
            action.triggered.connect(lambda:[self.set_collapsed(c,False) for c in list(self.collapsed)])
        return menu

    def menu(self,pos):
        header=self.table.horizontalHeader();menu=self.create_menu(header.logicalIndexAt(pos))
        if menu.actions():menu.exec(header.mapToGlobal(pos))

    def eventFilter(self,watched,event):
        return event.type()==QEvent.Type.ToolTip
