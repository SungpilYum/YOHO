"""Exercise review controls in the frozen application as well as source."""
from PySide6.QtCore import Qt,QEvent,QPointF,QPoint
from PySide6.QtGui import QMouseEvent,QPalette
from PySide6.QtWidgets import QApplication,QStyleOptionViewItem


def exercise(window):
    table=window.table;segment=window.doc.segments[0]
    def color():
        option=QStyleOptionViewItem()
        table.itemDelegate().initStyleOption(option,table.model().index(0,3))
        return option.palette.color(QPalette.ColorRole.Text).name()
    def double(button):
        event=QMouseEvent(QEvent.Type.MouseButtonDblClick,QPointF(10,10),QPointF(button.mapToGlobal(QPoint(10,10))),
            Qt.MouseButton.LeftButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(button,event)
    table.item(0,3).setText('사용자 검증 수정본')
    assert color()=='#1565c0'
    window.revision_controls.show(0,3)
    ai=window.revision_controls.buttons['ai'];pen=window.revision_controls.buttons['user']
    assert ai.x()==pen.x() and ai.y()<pen.y() and not ai.toolTip()
    QApplication.sendEvent(ai,QEvent(QEvent.Type.Enter))
    assert table.item(0,3).text()=='사용자 검증 수정본' and not hasattr(window,'revision_preview')
    double(ai);assert color()=='#000000' and segment.text==segment.versions['text']['ai']
    window.revision_controls.show(0,3);double(pen)
    assert color()=='#1565c0' and segment.text=='사용자 검증 수정본'
    table.columns.create_menu(4).actions()[0].trigger()
    assert table.columnWidth(4)==16 and not table.isColumnHidden(4)
    table.columns.create_menu(4).actions()[0].trigger()
    assert not table.columns.is_collapsed(4) and table.horizontalHeaderItem(4).text()=='비언어'
    return {'left_stacked_buttons':True,'no_hover_preview':True,'double_click_restore':True,
        'user_blue_ai_black':True,'thin_column_hide_restore':True}
