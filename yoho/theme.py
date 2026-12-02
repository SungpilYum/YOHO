"""Warm paper palette and non-editing transcript decorations."""
from PySide6.QtCore import Qt, QRect, QSize
from PySide6.QtGui import QColor, QPalette, QBrush, QFontMetrics, QPen, QPainter, QIcon
from PySide6.QtWidgets import QApplication, QStyledItemDelegate, QStyleOptionViewItem, QStyle
from . import ui_resources
from .correction import CorrectionDelegate
from .revisions import FIELDS,is_edited


def revision_color(segment,col):
    return QColor("#1565c0" if col in FIELDS and is_edited(segment,FIELDS[col]) else "#000000")

SPEAKER_ID_ROLE = Qt.ItemDataRole.UserRole + 1
SPEAKER_NAME_ROLE = Qt.ItemDataRole.UserRole + 2
SPEAKERS = [('E4F0E9','35684E'),('E8EEF7','42628D'),('EFE9F5','77598D'),('F6EBE3','996646')]


def apply_theme():
    app = QApplication.instance()
    if app.property('yohoPaperTheme'):
        return
    app.setStyle('Fusion')
    palette = QPalette()
    for role, color in [(QPalette.ColorRole.Window,'#F7F5F0'),(QPalette.ColorRole.WindowText,'#2D3832'),
        (QPalette.ColorRole.Base,'#FFFFFF'),(QPalette.ColorRole.AlternateBase,'#FAFAF7'),
        (QPalette.ColorRole.Text,'#2D3832'),(QPalette.ColorRole.Button,'#FFFFFF'),
        (QPalette.ColorRole.ButtonText,'#37473E'),(QPalette.ColorRole.Highlight,'#DDEEE6'),
        (QPalette.ColorRole.HighlightedText,'#244E40'),(QPalette.ColorRole.PlaceholderText,'#838B82')]:
        palette.setColor(role,QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLESHEET)
    app.setProperty('yohoPaperTheme',True)


STYLESHEET = """
    QWidget {color:#2D3832;font-family:'Malgun Gothic','Apple SD Gothic Neo','Segoe UI';font-size:14px;}
    QMainWindow,QDialog {background:#F7F5F0;}
    QLabel {background:transparent;}
    QLabel#muted,QLabel#metadata {color:#657267;}
    QLabel#status {color:#657267;font-size:12px;}
    QLabel#correctionLegend {color:#657267;font-size:12px;}
    QListWidget#workList {background:#FFFFFF;border:1px solid #DEE2D7;border-radius:8px;padding:3px;outline:0;}
    QListWidget#workList::item {padding:5px 8px;color:#657267;font-size:12px;border-radius:4px;}
    QListWidget#workList::item:selected {background:#E7F1E9;color:#244E40;}
    QPushButton {background:#FFFFFF;border:1px solid #D6DCD1;border-radius:8px;padding:8px 15px;min-height:20px;}
    QPushButton:hover {background:#F0F5EF;border-color:#9AB7A6;}
    QPushButton:pressed {background:#E2EEE5;}
    QPushButton:focus {border:1px solid #247C73;}
    QPushButton:disabled {background:#F0F0E9;color:#9A9F95;border-color:#E1E4DA;}
    QPushButton#primaryButton {background:#247C73;color:#FFFFFF;border:1px solid #247C73;font-weight:600;}
    QPushButton#primaryButton:hover {background:#1D6D65;}
    QPushButton#primaryButton:disabled {background:#DEE8E0;color:#82978A;border-color:#DEE8E0;}
    QFrame#dropZone {border:1px dashed #A8BCAE;border-radius:14px;background:#FDFDF9;}
    QFrame#dropZone[compact="true"] {border:1px solid #DEE2D7;border-radius:10px;background:#FAFAF5;}
    QFrame#dropZone QLabel {background:transparent;border:0;}
    QWidget#playbackBar {background:#FFFFFF;border:1px solid #E0E3D9;border-radius:10px;}
    QWidget#playbackBar QLabel {background:transparent;border:0;color:#657468;font-size:12px;}
    QComboBox,QSpinBox,QLineEdit,QPlainTextEdit {background:#FFFFFF;color:#2D3832;border:1px solid #D6DCD1;padding:7px;border-radius:6px;selection-background-color:#DDEEE6;selection-color:#244E40;}
    QComboBox:focus,QSpinBox:focus,QLineEdit:focus,QPlainTextEdit:focus {border-color:#247C73;}
    QComboBox::drop-down {subcontrol-origin:padding;subcontrol-position:top right;width:24px;border:0;background:transparent;}
    QComboBox::down-arrow {image:url(:/yoho/down.png);width:8px;height:5px;}
    QSpinBox::up-button {subcontrol-origin:border;subcontrol-position:top right;width:20px;height:17px;border:0;background:transparent;}
    QSpinBox::down-button {subcontrol-origin:border;subcontrol-position:bottom right;width:20px;height:17px;border:0;background:transparent;}
    QSpinBox::up-arrow {image:url(:/yoho/up.png);width:8px;height:5px;}
    QSpinBox::down-arrow {image:url(:/yoho/down.png);width:8px;height:5px;}
    QComboBox QAbstractItemView {background:#FFFFFF;color:#2D3832;border:1px solid #D6DCD1;selection-background-color:#E7F1E9;selection-color:#244E40;}
    QCheckBox {spacing:8px;padding:5px 0;}
    QTableWidget {background:#FFFFFF;border:1px solid #DEE2D7;border-radius:8px;outline:0;}
    QTableWidget::item {border:0;}
    QTableWidget QLineEdit {border:1px solid #247C73;border-radius:3px;background:#FFFFFF;}
    QHeaderView::section {background:#F0F2EB;color:#5E6D61;font-size:12px;padding:10px 8px;border:0;border-bottom:1px solid #DEE2D7;}
    QProgressBar {border:0;background:#E4E9DF;border-radius:4px;min-height:7px;max-height:7px;}
    QProgressBar::chunk {background:#40998A;border-radius:4px;}
    QSlider::groove:horizontal {height:5px;background:#DFE5DA;border-radius:2px;}
    QSlider::sub-page:horizontal {background:#6BA895;border-radius:2px;}
    QSlider::handle:horizontal {background:#247C73;width:14px;margin:-5px 0;border-radius:7px;}
    QScrollBar:vertical {background:#F6F6F0;width:11px;margin:0;border:0;}
    QScrollBar::handle:vertical {background:#C7D1C5;min-height:30px;border-radius:5px;}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
    QScrollArea {border:0;background:transparent;}
    QMenu {background:#FFFFFF;border:1px solid #D6DCD1;padding:5px;}
    QMenu::item {padding:7px 18px;}
    QMenu::item:selected {background:#E7F1E9;}
    QToolTip {background:#334B3E;color:#FFFFFF;border:0;padding:6px;}
"""


class TranscriptDelegate(CorrectionDelegate):
    def __init__(self, window):
        super().__init__(window)

    def initStyleOption(self, option, index):
        super().initStyleOption(option,index)
        option.font.setPixelSize(self.window.transcript_font_size(index.column()))
        option.fontMetrics=QFontMetrics(option.font)
        color=revision_color(self.window.doc.segments[index.row()],index.column())
        option.palette.setColor(QPalette.ColorRole.Text,color)
        option.palette.setColor(QPalette.ColorRole.HighlightedText,color)

    def sizeHint(self, option, index):
        if self.window.table.columns.is_collapsed(index.column()):return QSize(16,70)
        opt=QStyleOptionViewItem(option)
        self.initStyleOption(opt,index)
        width=max(40,self.window.table.columnWidth(index.column())-60)
        height=opt.fontMetrics.boundingRect(QRect(0,0,width,10000),Qt.TextFlag.TextWordWrap,str(index.data() or '')).height()
        return QSize(width+24,max(70,height+26))

    def paint(self, painter, option, index):
        opt=QStyleOptionViewItem(option)
        self.initStyleOption(opt,index)
        selected=bool(opt.state & QStyle.StateFlag.State_Selected)
        opt.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus)
        background=QColor('#EAF4EE' if index.row()==self.window._playing_row else '#FFFFFF')
        if self.window.doc.segments[index.row()].revision_unmatched:background=QColor('#FFF6E5')
        opt.backgroundBrush=QBrush(background)
        rect=QRect(opt.rect)
        if self.window.table.columns.is_collapsed(index.column()):
            painter.fillRect(rect,QColor('#F0F2ED'));return
        segment=self.window.doc.segments[index.row()]
        has_user=index.column() in FIELDS and segment.versions.get(FIELDS[index.column()],{}).get('user') is not None
        inset=36 if has_user else 0
        if has_user:opt.icon=QIcon()
        painter.save()
        painter.fillRect(rect,background)
        if index.column()==2:
            speaker=str(index.data(SPEAKER_ID_ROLE) or '')
            name=str(index.data(SPEAKER_NAME_ROLE) or '')
            opt.text=''
            icon=QIcon(opt.icon)
            opt.icon=QIcon()
            self.window.table.style().drawControl(QStyle.ControlElement.CE_ItemViewItem,opt,painter,self.window.table)
            color_index=(sum((ord(c)-64) for c in speaker if 'A'<=c<='Z')-1)%len(SPEAKERS)
            bg,fg=SPEAKERS[color_index] if speaker!='미지정' else ('EEF0EA','7A8478')
            width=max(30,opt.fontMetrics.horizontalAdvance(speaker)+18)
            badge=QRect(rect.left()+10+inset,rect.center().y()-13,width,27)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#'+bg))
            painter.drawRoundedRect(badge,7,7)
            painter.setFont(opt.font)
            painter.setPen(revision_color(segment,index.column()))
            painter.drawText(badge,Qt.AlignmentFlag.AlignCenter,speaker)
            if name:
                label=QRect(badge.right()+8,rect.top(),max(0,rect.right()-badge.right()-17-(18 if not icon.isNull() else 0)),rect.height())
                painter.setPen(revision_color(segment,index.column()))
                painter.drawText(label,Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    opt.fontMetrics.elidedText(name,Qt.TextElideMode.ElideRight,label.width()))
            if not icon.isNull():
                icon.paint(painter,QRect(rect.right()-18,rect.center().y()-6,12,12))
        else:
            opt.rect=rect.adjusted(11+inset,9,-11,-9)
            self.window.table.style().drawControl(QStyle.ControlElement.CE_ItemViewItem,opt,painter,self.window.table)
        painter.setPen(QPen(QColor('#EEF0E9'),1))
        painter.drawLine(rect.bottomLeft(),rect.bottomRight())
        if selected:
            painter.setPen(QPen(QColor('#78A693'),1))
            painter.drawLine(rect.topLeft(),rect.topRight())
            painter.drawLine(rect.bottomLeft(),rect.bottomRight())
            if index.column()==0:painter.drawLine(rect.topLeft(),rect.bottomLeft())
            if index.column()==self.window.table.columnCount()-1:painter.drawLine(rect.topRight(),rect.bottomRight())
        painter.restore()
