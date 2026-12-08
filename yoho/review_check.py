"""Exercise review controls in the frozen application as well as source."""
from PySide6.QtCore import QEvent
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication,QStyleOptionViewItem


def exercise(window):
    table=window.table;segment=window.doc.segments[0]
    preferences=window.preferences
    user_color=getattr(preferences, f'{preferences.theme}_user').lower()
    ai_color=getattr(preferences, f'{preferences.theme}_ai').lower()
    def color():
        option=QStyleOptionViewItem()
        table.itemDelegate().initStyleOption(option,table.model().index(0,3))
        return option.palette.color(QPalette.ColorRole.Text).name()
    table.item(0,3).setText('사용자 검증 수정본')
    assert color()==user_color
    table.scrollToItem(table.item(0,3))
    QApplication.processEvents()
    buttons = window.revision_controls.visible[(segment.id, 3)]
    ai, pen = buttons['ai'], buttons['user']
    assert ai.isVisible() and pen.isVisible()
    assert ai.x()==pen.x() and ai.y()<pen.y() and not ai.toolTip()
    QApplication.sendEvent(ai,QEvent(QEvent.Type.Enter))
    assert table.item(0,3).text()=='사용자 검증 수정본' and not hasattr(window,'revision_preview')
    ai.click();assert color()==ai_color and segment.text==segment.versions['text']['ai']
    pen.click()
    assert color()==user_color and segment.text=='사용자 검증 수정본'
    table.columns.create_menu(4).actions()[0].trigger()
    assert table.columnWidth(4)==16 and not table.isColumnHidden(4)
    table.columns.create_menu(4).actions()[0].trigger()
    assert not table.columns.is_collapsed(4) and table.horizontalHeaderItem(4).text()=='비언어'
    return {'left_stacked_buttons':True,'no_hover_preview':True,'single_click_restore':True,'visible_without_hover':True,
        'revision_text_colors':True,'thin_column_hide_restore':True}
