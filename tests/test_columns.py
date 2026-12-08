import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication,QStyleOptionViewItem,QHeaderView
from PySide6.QtTest import QTest
from yoho.app import MainWindow
from yoho.domain import Transcript,Segment
from yoho.preferences import Preferences


def window():
    app=QApplication.instance() or QApplication([])
    w=MainWindow(preferences=Preferences(),workspace_enabled=False)
    w.doc=Transcript('test.wav',[Segment(0,1,'AI 원문','A'),Segment(1,2,'다음','B')])
    w.set_doc();w.show();app.processEvents()
    return app,w


def color(w,row,col):
    option=QStyleOptionViewItem()
    w.table.itemDelegate().initStyleOption(option,w.table.model().index(row,col))
    return option.palette.color(QPalette.ColorRole.Text).name()


def test_restoration_colors_and_user_overwrite():
    app,w=window()
    try:
        assert color(w,0,3)==w.preferences.light_ai.lower()
        w.table.item(0,3).setText('사용자 수정')
        assert color(w,0,3)==w.preferences.light_user.lower()
        sid=w.doc.segments[0].id
        app.processEvents()
        buttons = w.revision_controls.visible[(sid, 3)]
        QTest.mouseClick(buttons['ai'],Qt.MouseButton.LeftButton)
        assert color(w,0,3)==w.preferences.light_ai.lower() and w.table.item(0,3).text()=='AI 원문'
        QTest.mouseClick(buttons['user'],Qt.MouseButton.LeftButton)
        assert color(w,0,3)==w.preferences.light_user.lower() and w.table.item(0,3).text()=='사용자 수정'
        w.restore_revision(sid,3,'ai');w.begin_correction(sid,3)
        editor=w.table.itemDelegate().active_editor;editor.setText('새 수정본')
        QTest.keyClick(editor,Qt.Key.Key_Return);app.processEvents()
        assert w.doc.segments[0].versions['text']['user']=='새 수정본'
        assert color(w,0,3)==w.preferences.light_user.lower()
        w.table.itemDelegate().close_active()
        w.table.item(0,4).setText('(침묵)');assert color(w,0,4)==w.preferences.light_user.lower()
        w.restore_revision(sid,4,'ai');assert color(w,0,4)==w.preferences.light_ai.lower()
    finally:w.dirty=False;w.close();app.processEvents()


def test_header_hide_restore_preserves_data_and_skips_keyboard_column():
    app,w=window()
    try:
        columns=w.table.columns;header=w.table.horizontalHeader()
        original=w.doc.segments[0].text
        w.begin_correction(w.doc.segments[0].id,3)
        w.table.itemDelegate().active_editor.setText('숨기기 전 초안')
        columns.create_menu(3).actions()[0].trigger();app.processEvents()
        assert columns.is_collapsed(3) and w.table.columnWidth(3)==16
        assert not w.table.isColumnHidden(3) and w.doc.segments[0].text=='숨기기 전 초안'
        assert header.sectionResizeMode(3)==QHeaderView.ResizeMode.Fixed
        assert w.table.rowHeight(0)<150
        w.begin_correction(w.doc.segments[0].id,2)
        editor=w.table.itemDelegate().active_editor
        QTest.keyClick(editor,Qt.Key.Key_Tab);app.processEvents()
        assert w.table.itemDelegate().active_editor.column==4
        w.table.itemDelegate().close_active()
        columns.create_menu(3).actions()[0].trigger();app.processEvents()
        assert not columns.is_collapsed(3) and w.table.horizontalHeaderItem(3).text()=='대화'
        assert header.sectionResizeMode(3)==QHeaderView.ResizeMode.Stretch
        assert w.doc.segments[0].text=='숨기기 전 초안'
        for col in range(5):columns.set_collapsed(col,True)
        columns.create_menu(0).actions()[-1].trigger()
        assert not columns.collapsed and w.table.item(0,3).text()=='숨기기 전 초안'
    finally:w.dirty=False;w.close();app.processEvents()
