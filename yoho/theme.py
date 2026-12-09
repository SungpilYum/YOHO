"""Warm paper palette and non-editing transcript decorations."""
from zlib import crc32
from math import ceil

from PySide6.QtCore import Qt, QRect, QSize, QPointF
from PySide6.QtGui import QColor, QPalette, QBrush, QFontMetrics, QPen, QPainter, QPainterPath, QIcon, QTextLayout, QTextOption
from PySide6.QtWidgets import QApplication, QStyledItemDelegate, QStyleOptionViewItem, QStyle, QToolTip
from . import ui_resources
from .correction import CorrectionDelegate
from .revisions import FIELDS, is_edited, visible_revision
from .review_warnings import visible_warning
from .workbench_theme import FONT_FAMILY, register_fonts


def dark(preferences=None):
    return bool(preferences and preferences.theme=='dark')


def theme_color(preferences,key):
    light={'base':'#FFFFFF','window':'#F7F5F0','playing':'#EAF4EE','unmatched':'#FFF6E5','collapsed':'#F0F2ED','line':'#EEF0E9','badge':'#E4F0E9'}
    night={'base':'#20262E','window':'#171C23','playing':'#223E3A','unmatched':'#4B3B26','collapsed':'#29323D','line':'#35414E','badge':'#344653'}
    return (night if dark(preferences) else light)[key]


def revision_color(segment,col,preferences=None):
    edited=col in FIELDS and is_edited(segment,FIELDS[col])
    if preferences:
        return QColor(getattr(preferences,preferences.theme+('_user' if edited else '_ai')))
    return QColor('#1565c0' if edited else '#000000')

SPEAKER_ID_ROLE = Qt.ItemDataRole.UserRole + 1
SPEAKER_NAME_ROLE = Qt.ItemDataRole.UserRole + 2

SPEAKER_STYLES = (
    (('#FFF2BF', '#75531A'), ('#4A4010', '#DEC28B')),
    (('#DCEBFF', '#205B99'), ('#253A70', '#9AC9FC')),
    (('#FFE3E8', '#9A4257'), ('#652530', '#FF8799')),
    (('#E5F5D1', '#4F692A'), ('#30451B', '#B7DF6B')),
    (('#F0E6FF', '#724F96'), ('#482B64', '#CB9FFF')),
    (('#D9F6F1', '#326C66'), ('#134649', '#54E1D0')),
)
UNKNOWN_STYLE = (('#ECEEF2', '#625E54'), ('#303541', '#9BA4B5'))


def speaker_style(speaker, preferences):
    mode = dark(preferences)
    if speaker in ('', '미지정', '화자 확인 필요') or speaker.startswith('확인 ·'):
        return UNKNOWN_STYLE[mode]
    if speaker.isascii() and speaker.isalpha() and speaker.isupper():
        index = 0
        for letter in speaker:
            index = index * 26 + ord(letter) - 64
    else:
        index = crc32(speaker.encode('utf-8')) + 1
    return SPEAKER_STYLES[(index - 1) % len(SPEAKER_STYLES)][mode]


def transcript_background(segment, preferences, *, playing=False, neutral=None):
    if segment.revision_unmatched:
        return QColor(theme_color(preferences, 'unmatched'))
    return QColor(theme_color(preferences, 'playing') if playing else neutral or theme_color(preferences, 'base'))


def apply_theme(preferences=None):
    app=QApplication.instance();app.setStyle('Fusion')
    register_fonts()
    night=dark(preferences)
    palette=QPalette()
    for role,color in [(QPalette.ColorRole.Window,theme_color(preferences,'window')),
        (QPalette.ColorRole.Base,theme_color(preferences,'base')),
        (QPalette.ColorRole.AlternateBase,theme_color(preferences,'collapsed')),
        (QPalette.ColorRole.WindowText,'#e6edf3' if night else '#2D3832'),
        (QPalette.ColorRole.Text,'#e6edf3' if night else '#2D3832'),
        (QPalette.ColorRole.Button,theme_color(preferences,'base')),
        (QPalette.ColorRole.ButtonText,'#e6edf3' if night else '#37473E'),
        (QPalette.ColorRole.Highlight,'#355B70' if night else '#DDEEE6'),
        (QPalette.ColorRole.HighlightedText,'#FFFFFF' if night else '#244E40'),
        (QPalette.ColorRole.PlaceholderText,'#ADB9C7' if night else '#838B82')]:palette.setColor(role,QColor(color))
    app.setPalette(palette)
    css=STYLESHEET.replace("'Malgun Gothic'", f"'{FONT_FAMILY}','Malgun Gothic'")
    if night:
        import re
        colors={'#FFFFFF':'#20262E','#F7F5F0':'#171C23','#2D3832':'#e6edf3',
            '#37473E':'#e6edf3','#657267':'#ADB9C7','#657468':'#ADB9C7',
            '#D6DCD1':'#495663','#DEE2D7':'#495663','#E0E3D9':'#495663',
            '#F0F2EB':'#29323D','#5E6D61':'#C0CDDA','#FDFDF9':'#20262E',
            '#FAFAF5':'#20262E','#FAFAF7':'#20262E','#F0F5EF':'#304638',
            '#E7F1E9':'#355B70','#244E40':'#FFFFFF','#DDEEE6':'#355B70',
            '#F0F0E9':'#242B34','#9A9F95':'#83919E','#E1E4DA':'#3C4651',
            '#DEE8E0':'#2C4140','#82978A':'#A2B8AF','#E4E9DF':'#34414F',
            '#F6F6F0':'#171C23','#C7D1C5':'#526171','#E2EEE5':'#344C44',
            '#9AB7A6':'#739C8B','#A8BCAE':'#637C72','#9EBEA8':'#637C72'}
        css=re.sub(r'#[0-9A-Fa-f]{6}',lambda m:colors.get(m[0],m[0]),css)
    app.setStyleSheet(css + button_styles(night));app.setProperty('yohoPaperTheme',True)


def set_button_role(button, role):
    if button.objectName() != role:
        button.setObjectName(role)
        button.style().unpolish(button)
        button.style().polish(button)
        button.update()


def button_styles(night):
    # Each role defines its normal, hover, pressed, label and border colors.
    if night:
        neutral = ('#302822', '#403026', '#513526', '#F8E5D7', '#805C48')
        secondary = ('#482E23', '#583526', '#683D28', '#FFDFC7', '#A86C46')
        stop = ('#562C27', '#692F28', '#7A352D', '#FFE5DF', '#BC7566')
        disabled_bg, disabled_text, disabled_border = '#302B29', '#ADA099', '#574D48'
        focus, progress, speaker_progress = '#FFD083', '#FFA158', '#58C8B5'
    else:
        neutral = ('#FFFAF6', '#FFF0E4', '#F8DECD', '#4E291E', '#D9B9A8')
        secondary = ('#FFE8D6', '#FFDEC3', '#FACAA5', '#6D2C16', '#D5966C')
        stop = ('#FBE5DF', '#F9D8CF', '#F1C2B7', '#7F3027', '#C8897D')
        disabled_bg, disabled_text, disabled_border = '#F3ECE7', '#77645A', '#DFD1C8'
        focus, progress, speaker_progress = '#55230F', '#BD520F', '#187D73'
    primary = (
        'qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #B94B0A,stop:1 #A43C0B)',
        '#A9400B', '#87300F', '#FFFFFF', '#96370B',
    )
    styles = [
        'QPushButton {border-radius:9px;padding:8px 15px;min-height:20px;}',
        'QToolButton {border-radius:5px;padding:0;}',
        f'QProgressBar::chunk {{background:{progress};}}',
        f'QProgressBar#speakerMeter::chunk {{background:{speaker_progress};}}',
    ]
    for selector, (base, hover, pressed, label, border) in (
        ('QPushButton', neutral),
        ('QToolButton', neutral),
        ('QPushButton#primaryButton', primary),
        ('QPushButton#secondaryButton', secondary),
        ('QPushButton#stopButton', stop),
    ):
        styles.extend((
            f'{selector} {{background:{base};color:{label};border:2px solid {border};}}',
            f'{selector}:enabled:hover {{background:{hover};}}',
            f'{selector}:enabled:pressed {{background:{pressed};}}',
            f'{selector}:enabled:focus {{border-color:{focus};}}',
            f'{selector}:disabled {{background:{disabled_bg};color:{disabled_text};border-color:{disabled_border};}}',
        ))
    styles.extend((
        'QPushButton#primaryButton {font-weight:600;}',
        'QPushButton:enabled:pressed {padding:9px 15px 7px;}',
        'QToolButton:enabled:pressed {padding-top:1px;}',
    ))
    return '\n'.join(styles)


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
    QFrame#dropZone {border:1px dashed #A8BCAE;border-radius:14px;background:#FDFDF9;}
    QFrame#dropZone[compact="true"] {border:1px solid #DEE2D7;border-radius:10px;background:#FAFAF5;}
    QFrame#dropZone QLabel {background:transparent;border:0;}
    QWidget#playbackBar {background:#FFFFFF;border:1px solid #E0E3D9;border-radius:10px;}
    QWidget#playbackBar QLabel {background:transparent;border:0;color:#657468;font-size:12px;}
    QComboBox,QSpinBox,QDoubleSpinBox,QLineEdit,QPlainTextEdit {background:#FFFFFF;color:#2D3832;border:1px solid #D6DCD1;padding:7px;border-radius:6px;selection-background-color:#DDEEE6;selection-color:#244E40;}
    QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus,QLineEdit:focus,QPlainTextEdit:focus {border-color:#247C73;}
    QComboBox::drop-down {subcontrol-origin:padding;subcontrol-position:top right;width:24px;border:0;background:transparent;}
    QComboBox::down-arrow {image:url(:/yoho/down.png);width:8px;height:5px;}
    QSpinBox::up-button,QDoubleSpinBox::up-button {subcontrol-origin:border;subcontrol-position:top right;width:20px;height:17px;border:0;background:transparent;}
    QSpinBox::down-button,QDoubleSpinBox::down-button {subcontrol-origin:border;subcontrol-position:bottom right;width:20px;height:17px;border:0;background:transparent;}
    QSpinBox::up-arrow,QDoubleSpinBox::up-arrow {image:url(:/yoho/up.png);width:8px;height:5px;}
    QSpinBox::down-arrow,QDoubleSpinBox::down-arrow {image:url(:/yoho/down.png);width:8px;height:5px;}
    QAbstractSpinBox QLineEdit {border:0;padding:0;background:transparent;}
    QComboBox QAbstractItemView {background:#FFFFFF;color:#2D3832;border:1px solid #D6DCD1;selection-background-color:#E7F1E9;selection-color:#244E40;}
    QCheckBox {spacing:8px;padding:5px 0;}
    QTableWidget {background:#FFFFFF;border:1px solid #DEE2D7;border-radius:8px;outline:0;}
    QTableWidget::item {border:0;}
    QTableWidget QLineEdit {border:1px solid #247C73;border-radius:3px;background:#FFFFFF;}
    QHeaderView::section {background:#F0F2EB;color:#5E6D61;font-size:12px;padding:10px 8px;border:0;border-bottom:1px solid #DEE2D7;}
    QProgressBar {border:0;background:#E4E9DF;border-radius:4px;min-height:12px;}
    QProgressBar::chunk {border-radius:4px;}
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
        if index.column() == 3 and self.window.preferences.dialogue_font:
            option.font.setFamily(self.window.preferences.dialogue_font)
        option.font.setPixelSize(self.window.transcript_font_size(index.column()))
        option.fontMetrics=QFontMetrics(option.font)
        segment = self.window.doc.segments[index.row()]
        color = (QColor(speaker_style(segment.speaker, self.window.preferences)[1]) if index.column() == 2
                 else revision_color(segment, index.column(), self.window.preferences))
        option.palette.setColor(QPalette.ColorRole.Text,color)
        option.palette.setColor(QPalette.ColorRole.HighlightedText,color)

    def warning(self, index):
        if index.isValid() and not self.window.table.columns.is_collapsed(index.column()):
            return visible_warning(self.window.doc.segments[index.row()], index.column())
        return ''

    @staticmethod
    def warning_rect(rect):
        return QRect(rect.right() - 24, rect.center().y() - 8, 16, 16)

    def helpEvent(self, event, view, option, index):
        if reason := self.warning(index):
            hit = self.warning_rect(option.rect)
            if hit.contains(event.pos()):
                QToolTip.showText(event.globalPos(), reason, view.viewport(), hit)
                return True
        return super().helpEvent(event, view, option, index)

    @staticmethod
    def paint_warning(painter, rect):
        painter.save()
        painter.translate(TranscriptDelegate.warning_rect(rect).topLeft())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        triangle = QPainterPath()
        triangle.moveTo(6.7, 1.8)
        triangle.quadTo(8, -.2, 9.3, 1.8)
        triangle.lineTo(15.1, 12.1)
        triangle.quadTo(16.6, 14.9, 13.9, 14.9)
        triangle.lineTo(2.1, 14.9)
        triangle.quadTo(-.6, 14.9, .9, 12.1)
        triangle.closeSubpath()
        painter.fillPath(triangle, QColor('#EF6B65'))
        painter.setPen(QPen(QColor('#151515'), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(8, 5, 8, 9)
        painter.drawPoint(8, 12)
        painter.restore()

    @staticmethod
    def wrapped_layout(text, font, width):
        layout = QTextLayout(text.replace('\n', '\u2028'), font)
        options = QTextOption()
        options.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(options)
        height = 0
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(max(1, width))
            line.setPosition(QPointF(0, height))
            height += line.height()
        layout.endLayout()
        return layout, ceil(height)

    def draw_wrapped_text(self, painter, view):
        layout, height = self.wrapped_layout(view.text, view.font, view.rect.width())
        painter.save()
        painter.setClipRect(view.rect)
        painter.setPen(view.palette.color(QPalette.ColorRole.Text))
        layout.draw(painter, QPointF(view.rect.x(), view.rect.y() + max(0, (view.rect.height() - height) // 2)))
        painter.restore()

    def sizeHint(self, option, index):
        minimum = self.window.minimum_transcript_row_height()
        if self.window.table.columns.is_collapsed(index.column()):
            return QSize(16, minimum)
        opt=QStyleOptionViewItem(option)
        self.initStyleOption(opt,index)
        segment = self.window.doc.segments[index.row()]
        revised = visible_revision(segment, index.column()) is not None
        inset = 34 if revised else 0
        warning_space = 20 if self.warning(index) else 0
        width = max(1, self.window.table.columnWidth(index.column()) - 22 - inset - warning_space)
        height = opt.fontMetrics.height()
        if index.column() in (3, 4) and not self.window.table.isColumnHidden(index.column()):
            _, height = self.wrapped_layout(opt.text, opt.font, width)
        if revised:
            minimum = max(minimum, self.window.revision_button_height() * 2 + 7)
        return QSize(width + 22 + inset + warning_space, max(minimum, height + self.window.transcript_row_padding() * 2))

    def paint(self, painter, option, index):
        opt=QStyleOptionViewItem(option)
        self.initStyleOption(opt,index)
        selected=bool(opt.state & QStyle.StateFlag.State_Selected)
        opt.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus)
        segment=self.window.doc.segments[index.row()]
        background = self.row_background(segment, playing=index.row() == self.window._playing_row)
        opt.backgroundBrush=QBrush(background)
        rect=QRect(opt.rect)
        if self.window.table.columns.is_collapsed(index.column()):
            painter.fillRect(rect,QColor(theme_color(self.window.preferences,'collapsed')))
            return
        warning_space = 20 if self.warning(index) else 0
        has_user = visible_revision(segment, index.column()) is not None
        inset=36 if has_user else 0
        if has_user:opt.icon=QIcon()
        painter.save()
        painter.fillRect(rect,background)
        pending = self.pending_speaker(segment.id) if index.column() == 2 else None
        if index.column() == 2 and (segment.speaker or pending):
            speaker = pending or str(index.data(SPEAKER_ID_ROLE) or '')
            name = self.window.doc.speaker_names.get(pending, '') if pending else str(index.data(SPEAKER_NAME_ROLE) or '')
            if pending:
                name = f'{name} · 선택' if name else '선택'
            opt.text=''
            icon=QIcon(opt.icon)
            opt.icon=QIcon()
            self.window.table.style().drawControl(QStyle.ControlElement.CE_ItemViewItem,opt,painter,self.window.table)
            width=max(30,opt.fontMetrics.horizontalAdvance(speaker)+18)
            badge=QRect(rect.left()+10+inset,rect.center().y()-13,width,27)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme_color(self.window.preferences,'badge')))
            painter.drawRoundedRect(badge,7,7)
            painter.setFont(opt.font)
            preferences = self.window.preferences
            color = QColor(speaker_style(speaker, preferences)[1])
            painter.setPen(color)
            painter.drawText(badge,Qt.AlignmentFlag.AlignCenter,speaker)
            if name:
                width = max(0, rect.right() - badge.right() - 17 - warning_space - (18 if not icon.isNull() else 0))
                label=QRect(badge.right()+8,rect.top(),width,rect.height())
                painter.drawText(label,Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    opt.fontMetrics.elidedText(name,Qt.TextElideMode.ElideRight,label.width()))
            if not icon.isNull():
                icon.paint(painter,QRect(rect.right()-18-warning_space,rect.center().y()-6,12,12))
        elif index.column() in (3, 4):
            pad = self.window.transcript_row_padding()
            opt.rect = rect.adjusted(11 + (34 if has_user else 0), pad, -11 - warning_space, -pad)
            self.draw_wrapped_text(painter, opt)
        else:
            opt.rect=rect.adjusted(11+inset,9,-11-warning_space,-9)
            self.window.table.style().drawControl(QStyle.ControlElement.CE_ItemViewItem,opt,painter,self.window.table)
        if warning_space:
            self.paint_warning(painter, rect)
        painter.setPen(QPen(QColor(theme_color(self.window.preferences,'line')),1))
        painter.drawLine(rect.bottomLeft(),rect.bottomRight())
        if selected:
            painter.setPen(QPen(QColor('#78A693'),1))
            painter.drawLine(rect.topLeft(),rect.topRight())
            painter.drawLine(rect.bottomLeft(),rect.bottomRight())
            if index.column()==0:painter.drawLine(rect.topLeft(),rect.bottomLeft())
            if index.column()==self.window.table.columnCount()-1:painter.drawLine(rect.topRight(),rect.bottomRight())
        painter.restore()
