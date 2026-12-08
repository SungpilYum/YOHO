"""Colors and line icons for the YOHO workbench."""
from functools import lru_cache
from pathlib import Path
from string import Template

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, QTemporaryDir, Qt
from PySide6.QtGui import QBrush, QColor, QFontDatabase, QIcon, QIntValidator, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QToolButton


FONT_FAMILY = "NanumSquareRoundOTF"
FONT_DIR = Path(__file__).with_name("assets") / "nanum-square-round"
BRAND_DIR = FONT_DIR.with_name("branding")


@lru_cache(maxsize=1)
def dialogue_fonts():
    register_fonts()
    installed = QFontDatabase.families()
    choices = [("나눔스퀘어라운드", "")]
    for label, candidates in (
        ("바탕체", ("BatangChe", "바탕체", "Batang", "AppleMyungjo", "AppleMyungjo Regular", "Noto Serif CJK KR")),
        ("시스템 고딕", ("Malgun Gothic", "맑은 고딕", "Apple SD Gothic Neo", "Noto Sans CJK KR")),
    ):
        family = next((name for name in candidates if name in installed), None)
        if family:
            choices.append((label, family))
    featured = {family for _, family in choices} | {FONT_FAMILY}
    return choices, [family for family in installed if family not in featured and not family.startswith("@")]


@lru_cache(maxsize=1)
def register_fonts():
    results = [
        QFontDatabase.addApplicationFont(str(FONT_DIR / f"NanumSquareRoundOTF{weight}.otf"))
        for weight in ("R", "B")
    ]
    return all(result >= 0 for result in results)


PALETTES = {
    "light": dict(
        window="#FBF7ED", rail="#F1EDE2", surface="#FBF7ED", line="#D6D1C5", tableBorder="#C6C1B6",
        text="#253349", muted="#625E54", selected="#E7E8E5", hover="#F1EDE2",
        edit="#E7E8E5", playing="#E7E8E5", accent="#304661", onAccent="#FBF7ED", pressed="#253349",
        hiddenColumn="#E8E5DD", hiddenColumnHeader="#F1EDE2",
        icon="#304661", icon2="#304661", focus="#304661", disabled="#E9E5DB",
        track="#DDD8CC", transcript="#A85422", speakers="#32796F",
        wave_played="#304661", wave_remaining="#C4C1B8",
    ),
    "dark": dict(
        window="#201F1D", rail="#292824", surface="#201F1D", line="#494640", tableBorder="#65615A",
        text="#DFE3EA", muted="#BFBAB0", selected="#303740", hover="#292824",
        edit="#303740", playing="#303740", accent="#A8BDD0", onAccent="#201F1D", pressed="#C1D1DE",
        hiddenColumn="#373530", hiddenColumnHeader="#302E29",
        icon="#A8BDD0", icon2="#A8BDD0", focus="#A8BDD0", disabled="#34322D",
        track="#494640", transcript="#E1A077", speakers="#80BDB1",
        wave_played="#A8BDD0", wave_remaining="#625F58",
    ),
}


def workbench_palette(colors):
    roles = QPalette.ColorRole
    palette = QPalette()
    for role, token in {
        roles.Window: 'window', roles.Base: 'surface', roles.AlternateBase: 'hover',
        roles.WindowText: 'text', roles.Text: 'text', roles.ButtonText: 'text', roles.Button: 'surface',
        roles.Highlight: 'selected', roles.HighlightedText: 'text', roles.PlaceholderText: 'muted',
        roles.ToolTipBase: 'surface', roles.ToolTipText: 'text', roles.Mid: 'line',
    }.items():
        palette.setColor(role, QColor(colors[token]))
    for role in (roles.WindowText, roles.Text, roles.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors['muted']))
    return palette


STYLES = Template("""
QWidget {color:$text;font-family:"$family","Malgun Gothic","Apple SD Gothic Neo","Segoe UI";font-size:14px;}
QMainWindow,QDialog,QWidget#previewShell,QWidget#previewPage,QStackedWidget {background:$window;}
QFrame#rail {background:$rail;border-right:1px solid $line;}
QFrame#previewHeader {background:$window;border-bottom:1px solid $line;}
QToolButton[windowControl="true"] {background:transparent;border:1px solid transparent;border-radius:8px;}
QToolButton[windowControl="true"]:hover {background:$hover;border-color:$line;}
QToolButton[windowControl="true"]:pressed {background:$selected;}
QToolButton[windowControl="true"]:focus {border-color:$focus;}
QToolButton#windowClose:hover {background:$disabled;}
QFrame[restyled="true"],QWidget#playbackBar,QFrame#progressBox {background:$surface;border:1px solid $line;border-radius:14px;}
QFrame#dropCard {background:$surface;border:1px dashed $icon;border-radius:16px;}
QFrame#dropCard[dragging="true"] {background:$hover;border:2px dashed $focus;}
QFrame#notice {background:$hover;border:1px solid $line;border-radius:9px;}
QFrame#previewTrash {background:$surface;border:1px dashed $line;border-radius:12px;}
QFrame#previewTrash[dragging="true"] {background:$selected;border:2px solid $focus;}
QFrame#managementFooter {background:$window;border-top:1px solid $line;}
QToolButton#addClient {background:$selected;border-color:$line;color:$accent;font-size:20px;font-weight:700;}
QToolButton#addClient:hover {background:$hover;border-color:$focus;}
QLabel#previewPageTitle {color:$accent;font-size:29px;font-weight:700;}
QLineEdit#transcriptTitleInput {font-size:25px;font-weight:700;padding:2px 7px;}
QLabel#brandLogo {font-size:23px;font-weight:700;}
QLabel#previewSection {font-size:18px;font-weight:700;}
QLabel#dropTitle {font-size:21px;font-weight:700;}
QLabel#formatChip {background:$hover;color:$muted;border:1px solid $line;border-radius:5px;
    padding:3px 8px;font-family:"Cascadia Mono","Consolas",monospace;font-size:12px;}
QLabel#muted,QLabel#metadata,QLabel#status,QLabel#correctionLegend {color:$muted;font-size:12px;}
QPushButton,QToolButton {background:$surface;border:1px solid $line;border-radius:11px;color:$text;}
QPushButton {padding:7px 14px;min-height:20px;font-weight:700;}
QPushButton:hover,QToolButton:hover {background:$hover;}
QPushButton:pressed {background:$selected;}
QToolButton:pressed {background:$selected;}
QPushButton:focus,QToolButton:focus {border-color:$focus;}
QPushButton#primaryButton,QPushButton#previewPrimary {
    background:$accent;border-color:$accent;color:$onAccent;font-weight:700;
}
QPushButton#primaryButton:hover,QPushButton#previewPrimary:hover,
QPushButton#primaryButton:pressed,QPushButton#previewPrimary:pressed {background:$pressed;}
QPushButton#stopButton {background:$hover;border-color:$accent;}
QPushButton#transcriptionChoice:checked {background:$selected;border-color:$accent;}
QLabel#resumeModel {background:$surface;border:1px solid $line;border-radius:8px;padding:4px 8px;}
QPushButton#speakerEdit {background:transparent;padding-right:24px;}
QPushButton#speakerEdit:hover,QPushButton#speakerEdit:open {background:$hover;}
QPushButton#speakerEdit::menu-indicator {
    image:url("$down");width:12px;height:10px;subcontrol-origin:border;subcontrol-position:right center;right:7px;
}
QPushButton:disabled,QPushButton#primaryButton:disabled,QPushButton#previewPrimary:disabled {
    background:$disabled;border-color:$line;color:$muted;
}
QPushButton#nav {text-align:left;background:transparent;border-color:transparent;padding-left:13px;font-weight:400;}
QPushButton#nav:hover {background:$hover;}
QPushButton#nav:checked {background:$selected;border-color:transparent;font-weight:700;}
QPushButton#nav:focus {border-color:$focus;}
QPushButton#plain {background:transparent;border-color:transparent;}
QPushButton#plain:hover {background:$hover;}
QPushButton#plain:focus {border-color:$focus;}
QToolButton#titlePencil {background:transparent;border:1px solid transparent;border-radius:8px;}
QToolButton#titlePencil:hover {background:$hover;border-color:$line;}
QToolButton#titlePencil:focus {border-color:$focus;}
QPushButton#dropChoose {
    background:transparent;border-color:transparent;color:$muted;font-size:13px;font-weight:400;padding:3px 8px;
}
QPushButton#dropChoose:hover {background:$hover;color:$text;}
QPushButton#dropChoose:focus {border-color:$focus;}
QComboBox,QSpinBox,QDoubleSpinBox,QLineEdit,QPlainTextEdit {
    background:$surface;color:$text;border:1px solid $line;border-radius:11px;padding:6px;
    selection-background-color:$selected;selection-color:$text;
}
QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus,QLineEdit:focus,QPlainTextEdit:focus {border-color:$focus;}
QComboBox {padding:7px 28px 7px 11px;min-height:20px;font-weight:700;}
QComboBox:hover,QSpinBox:hover,QDoubleSpinBox:hover {border-color:$focus;}
QComboBox::drop-down {border:0;width:27px;subcontrol-origin:border;subcontrol-position:center right;}
QComboBox::down-arrow {image:url("$down");width:12px;height:10px;}
QSpinBox::up-button,QSpinBox::down-button,QDoubleSpinBox::up-button,QDoubleSpinBox::down-button {border:0;width:20px;}
QSpinBox::up-arrow,QDoubleSpinBox::up-arrow {image:url("$up");width:12px;height:10px;}
QSpinBox::down-arrow,QDoubleSpinBox::down-arrow {image:url("$down");width:12px;height:10px;}
QAbstractSpinBox QLineEdit {border:0;padding:0;background:transparent;}
QComboBox QAbstractItemView,QMenu {
    background:$surface;color:$text;border:1px solid $line;selection-background-color:$selected;selection-color:$text;
}
QMenu::item {padding:7px 16px;}
QMenu::separator {height:1px;background:$line;margin:3px 7px;}
QToolTip {background:$surface;color:$text;border:1px solid $line;padding:5px;}
QCheckBox {spacing:7px;}
QCheckBox#speakerAuto {spacing:7px;font-weight:700;padding:0 3px;}
QCheckBox#speakerAuto::indicator {width:31px;height:18px;image:url("$off");}
QCheckBox#speakerAuto::indicator:checked {image:url("$on");}
QCheckBox#speakerAuto::indicator:disabled {image:url("$auto_disabled");}
QFrame#roundedStepper {background:$surface;border:1px solid $line;border-radius:11px;}
QFrame#roundedStepper[fixed="false"] {background:$disabled;}
QFrame#roundedStepper QLineEdit {border:0;padding:0 2px;background:transparent;font-weight:700;}
QFrame#roundedStepper QLineEdit:focus {background:$hover;}
QFrame#roundedStepper QLineEdit:disabled,QLabel#stepperUnit:disabled {color:$muted;}
QLabel#stepperUnit {font-weight:700;}
QToolButton#numberStep {border:1px solid transparent;border-radius:8px;background:transparent;}
QToolButton#numberStep:hover {background:$hover;}
QToolButton#numberStep:pressed {background:$selected;}
QToolButton#numberStep:focus {border-color:$focus;}
QListWidget,QTableWidget,QTreeWidget {background:$surface;color:$text;border:1px solid $line;border-radius:12px;outline:0;}
QTableWidget#workbenchTranscript {border:0;border-radius:0;}
QListWidget::item {padding:12px 16px;border-bottom:1px solid $line;}
QListWidget::item:hover {background:$hover;}
QListWidget::item:selected {background:$selected;color:$text;}
QTreeWidget::item {padding:0 8px;border-bottom:1px solid $line;}
QTreeWidget::item:hover {background:$hover;}
QTreeWidget::item:selected {background:$selected;color:$text;}
QTabBar::tab {
    background:$surface;color:$muted;border:1px solid $line;border-radius:7px;
    min-width:94px;max-width:185px;padding:7px 11px;margin-right:4px;
}
QTabBar::tab:hover {background:$hover;}
QTabBar::tab:selected {background:$selected;color:$text;border-color:$focus;}
QTabBar[browsing="true"]::tab:selected {background:$surface;border-color:$line;color:$muted;}
QToolButton#tabClose {
    min-width:0;min-height:0;padding:0;border-radius:7px;background:transparent;
    border:1px solid transparent;color:$muted;font-size:15px;
}
QToolButton#tabClose:hover {background:$hover;border-color:$line;color:$text;}
QToolButton#tabClose:focus {border-color:$focus;}
QHeaderView::section {background:$hover;color:$text;border:0;border-bottom:1px solid $line;padding:10px 8px;}
QProgressBar {background:$track;border:0;border-radius:5px;min-height:10px;max-height:10px;}
QProgressBar::chunk {background:$transcript;border-radius:5px;}
QProgressBar#speakerMeter::chunk {background:$speakers;}
QFrame#progressBox QProgressBar {border-radius:4px;min-height:8px;max-height:8px;}
QFrame#progressBox QProgressBar::chunk {border-radius:4px;}
QSlider::groove:horizontal {background:$track;height:5px;border-radius:2px;}
QSlider::sub-page:horizontal {background:$icon;border-radius:2px;}
QSlider::handle:horizontal {background:$accent;width:13px;margin:-4px 0;border-radius:6px;}
QScrollArea {border:0;background:transparent;}
QScrollBar:vertical {background:$surface;width:11px;}
QScrollBar::handle:vertical {background:$line;border-radius:5px;min-height:35px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
""")


def icon(name, colors, highlighted=False):
    pixmap = QPixmap(96, 96)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(4, 4)
    painter.translate(1, 1)
    path = QPainterPath()

    if name == 'window-minimize':
        path.moveTo(5, 12); path.lineTo(17, 12)
    elif name == 'window-maximize':
        path.addRect(QRectF(5, 5, 12, 12))
    elif name == 'window-restore':
        path.addRect(QRectF(4, 8, 10, 10))
        path.moveTo(8, 8); path.lineTo(8, 4); path.lineTo(18, 4); path.lineTo(18, 14); path.lineTo(14, 14)
    elif name == 'window-close':
        path.moveTo(6, 6); path.lineTo(16, 16)
        path.moveTo(16, 6); path.lineTo(6, 16)
    elif name == "home":
        path.moveTo(3, 10); path.lineTo(11, 3); path.lineTo(19, 10)
        path.lineTo(19, 20); path.lineTo(14, 20); path.lineTo(14, 14)
        path.lineTo(8, 14); path.lineTo(8, 20); path.lineTo(3, 20); path.closeSubpath()
    elif name == "people":
        path.addEllipse(QRectF(7, 3, 7, 7))
        path.moveTo(3, 19); path.cubicTo(3, 11, 18, 11, 18, 19)
        path.moveTo(16, 4); path.cubicTo(21, 4, 21, 9, 17, 10)
        path.moveTo(18, 13); path.quadTo(22, 14, 22, 18)
    elif name in ("file", "drop"):
        path.moveTo(5, 2); path.lineTo(14, 2); path.lineTo(19, 7)
        path.lineTo(19, 20); path.lineTo(5, 20); path.closeSubpath()
        path.moveTo(14, 2); path.lineTo(14, 7); path.lineTo(19, 7)
        for x, height in enumerate((3, 6, 9, 6)):
            pos = 8 + x * 2.5
            path.moveTo(pos, 13 - height / 2); path.lineTo(pos, 13 + height / 2)
    elif name == 'precision':
        path.addEllipse(QRectF(2, 2, 15, 15))
        path.moveTo(15, 15); path.lineTo(21, 21)
        for x, height in ((6, 3), (9.5, 7), (13, 4)):
            path.moveTo(x, 9.5-height/2); path.lineTo(x, 9.5+height/2)
    elif name == 'fast-wave':
        for x, height in ((2, 4), (5, 7), (8, 10)):
            path.moveTo(x, 12-height/2); path.lineTo(x, 12+height/2)
        path.moveTo(17, 3); path.lineTo(12, 12); path.lineTo(18, 12)
        path.lineTo(15, 21); path.lineTo(22, 11); path.lineTo(17, 11); path.closeSubpath()
    elif name in ('row-merge-above', 'row-merge-below', 'row-merge-selected'):
        up = name == 'row-merge-above'
        target, source = (6, 17) if up else (17, 6)
        path.moveTo(3, target); path.lineTo(21, target)
        if name == 'row-merge-selected':
            path.moveTo(4, source); path.lineTo(7, 12); path.lineTo(11, target)
            path.moveTo(12, source); path.lineTo(12, target)
            path.moveTo(20, source); path.lineTo(17, 12); path.lineTo(13, target)
        else:
            path.moveTo(3, source); path.lineTo(9, source)
            path.moveTo(15, source); path.lineTo(21, source)
            path.moveTo(12, source); path.lineTo(12, target + (3 if up else -3))
            path.moveTo(9, target + (6 if up else -6)); path.lineTo(12, target + (3 if up else -3))
            path.lineTo(15, target + (6 if up else -6))
    elif name in ('row-insert-above', 'row-insert-below'):
        plus, line = (7, 17) if name == 'row-insert-above' else (17, 7)
        path.moveTo(3, line); path.lineTo(21, line)
        path.moveTo(8, plus); path.lineTo(16, plus)
        path.moveTo(12, plus - 4); path.lineTo(12, plus + 4)
    elif name == 'row-split':
        for y in (7, 17):
            path.moveTo(3, y); path.lineTo(9, y)
            path.moveTo(15, y); path.lineTo(21, y)
        for y in (3, 9, 15):
            path.moveTo(12, y); path.lineTo(12, y + 3)
    elif name == "settings":
        for y, x in ((5, 7), (11, 15), (17, 10)):
            path.moveTo(3, y); path.lineTo(x - 2, y)
            path.addEllipse(QRectF(x - 2, y - 2, 4, 4))
            path.moveTo(x + 2, y); path.lineTo(20, y)
    elif name == "trash":
        path.moveTo(3, 6); path.lineTo(19, 6)
        path.moveTo(8, 6); path.lineTo(8, 3); path.lineTo(14, 3); path.lineTo(14, 6)
        path.moveTo(5, 8); path.lineTo(6, 19); path.lineTo(16, 19); path.lineTo(17, 8)
        for x in (9, 13):
            path.moveTo(x, 9); path.lineTo(x, 16)
    elif name in ("undo", "redo"):
        if name == "redo":
            painter.translate(22, 0)
            painter.scale(-1, 1)
        path.moveTo(10, 4); path.lineTo(4, 9); path.lineTo(10, 14)
        path.moveTo(5, 9); path.lineTo(14, 9); path.cubicTo(22, 9, 22, 19, 15, 19)
    else:
        path.moveTo(4, 14)
        path.cubicTo(-1, 12, 1, 6, 5, 6)
        path.cubicTo(5, 2, 10, 1, 12, 4)
        path.cubicTo(15, 1, 20, 4, 19, 7)
        path.cubicTo(23, 7, 24, 14, 18, 15)
        path.cubicTo(19, 20, 17, 21, 13, 17)
        path.cubicTo(9, 19, 7, 17, 7, 15)
        path.quadTo(5, 16, 4, 14)
        for x, height in enumerate((3, 6, 9, 7, 4)):
            pos = 6 + 2.5 * x
            path.moveTo(pos, 10 - height / 2); path.lineTo(pos, 10 + height / 2)

    gradient = QLinearGradient(QPointF(1, 1), QPointF(22, 22))
    control = name.startswith('window-')
    gradient.setColorAt(0, QColor(colors['text' if control else 'icon']))
    gradient.setColorAt(1, QColor(colors['text' if control else 'icon2']))
    solid = Qt.PenStyle.SolidLine
    rounded = Qt.PenCapStyle.RoundCap
    if highlighted and colors is PALETTES["dark"]:
        glow = QColor(colors["icon"])
        glow.setAlpha(42)
        painter.setPen(QPen(QBrush(glow), 3.7, solid, rounded))
        painter.drawPath(path)
    painter.setPen(QPen(QBrush(gradient), 1.7, solid, rounded, Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(path)
    painter.end()
    return keep_icon_colors(pixmap)


def brand_logo(mode, icon_size, wordmark_height):
    wordmark = QPixmap(str(BRAND_DIR / f"wide-round-{mode}.png"))
    if wordmark.isNull():
        return wordmark
    ratio = 2
    mark = wordmark.scaledToHeight(wordmark_height * ratio, Qt.TransformationMode.SmoothTransformation)
    icon_extent = icon_size * ratio
    gap = max(3, icon_size // 14) * ratio
    logo = QPixmap(icon_extent + gap + mark.width(), icon_extent)
    logo.fill(Qt.GlobalColor.transparent)
    with QPainter(logo) as painter:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        symbol = icon("brand", PALETTES[mode], highlighted=True).pixmap(icon_extent, icon_extent)
        painter.drawPixmap(QRect(0, 0, icon_extent, icon_extent), symbol)
        painter.drawPixmap(icon_extent + gap, (icon_extent - mark.height()) // 2 + ratio, mark)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(logo.rect(), QColor(PALETTES[mode]["accent"]))
    logo.setDevicePixelRatio(ratio)
    return logo


def spinning_icon(angle, colors):
    pixmap = QPixmap(40, 40)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    ring = QRectF(7, 7, 26, 26)
    painter.setPen(QPen(QColor(colors["line"]), 3.5))
    painter.drawEllipse(ring)
    painter.setPen(QPen(QBrush(QColor(colors["icon"])), 3.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawArc(ring, -angle * 16, -105 * 16)
    painter.end()
    return keep_icon_colors(pixmap)


def keep_icon_colors(pixmap):
    result = QIcon()
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Active, QIcon.Mode.Selected):
        result.addPixmap(pixmap, mode)
    return result


class ControlArt:
    """Render theme-matched line icons and switch indicators for Qt's styles."""

    def __init__(self):
        self.directory = QTemporaryDir()
        self.assets = {}

    def icons(self, mode, colors):
        if mode not in self.assets:
            art = {}
            for name in ("down", "up", "back", "plus", "minus", "pencil", "on", "off", "auto_disabled"):
                art[name] = self.draw(mode, name, colors)
            self.assets[mode] = art
        return self.assets[mode]

    def draw(self, mode, name, colors):
        switch = name in ("on", "off", "auto_disabled")
        width, height = (31, 18) if switch else (16, 16)
        pixmap = QPixmap(width * 2, height * 2)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.scale(2, 2)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        muted_icon = name in ("up", "down", "back", "pencil")
        accent = colors["icon2"] if mode == "dark" else colors["accent"]
        ink = QColor(colors["muted"] if muted_icon else accent)
        painter.setPen(QPen(ink, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if switch:
            active = name == "on"
            painter.setPen(QPen(QColor(colors["accent"] if active else colors["line"]), 1))
            background = colors["accent"] if active else colors["disabled"] if name == "auto_disabled" else colors["track"]
            painter.setBrush(QColor(background))
            painter.drawRoundedRect(QRectF(.5, .5, 30, 17), 8.5, 8.5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors["onAccent"] if active else colors["muted"] if name == "auto_disabled" else colors["surface"]))
            painter.drawEllipse(QRectF(17 if active else 3, 3, 12, 12))
        elif name in ("up", "down"):
            edge, point = (10, 6) if name == "up" else (6, 10)
            painter.drawPolyline(QPolygonF([QPointF(3.5, edge), QPointF(8, point), QPointF(12.5, edge)]))
        elif name == "back":
            painter.drawPolyline(QPolygonF([QPointF(10, 3.5), QPointF(6, 8), QPointF(10, 12.5)]))
        elif name == "pencil":
            painter.drawPolygon(QPolygonF([QPointF(3, 13), QPointF(4, 9), QPointF(11, 2),
                                           QPointF(14, 5), QPointF(7, 12)]))
            painter.drawLine(QPointF(9.5, 3.5), QPointF(12.5, 6.5))
        else:
            painter.drawLine(QPointF(3.5, 8), QPointF(12.5, 8))
            if name == "plus":
                painter.drawLine(QPointF(8, 3.5), QPointF(8, 12.5))
        painter.end()
        path = Path(self.directory.path()) / f"{mode}-{name}.png"
        if not pixmap.save(str(path), "PNG"):
            raise OSError(f"컨트롤 아이콘을 만들 수 없습니다: {name}")
        return path.as_posix()


class SpeakerStepper(QFrame):
    def __init__(self, spin):
        super().__init__()
        self.spin = spin
        self.setObjectName("roundedStepper")
        self.setFixedSize(116, 36)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)
        self.minus = self.step_button("화자 수 줄이기", spin.stepDown)
        self.plus = self.step_button("화자 수 늘리기", spin.stepUp)
        self.entry = QLineEdit(str(spin.value()))
        self.entry.setAccessibleName("화자 수")
        self.entry.setValidator(QIntValidator(spin.minimum(), spin.maximum(), self.entry))
        self.entry.setMaxLength(len(str(spin.maximum())))
        self.entry.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.entry.setFixedSize(26, 30)
        self.entry.installEventFilter(self)
        self.entry.textEdited.connect(self.apply_input)
        self.unit = QLabel(spin.suffix())
        self.unit.setObjectName("stepperUnit")
        self.unit.setFixedWidth(19)
        layout.addWidget(self.minus)
        layout.addSpacing(3)
        layout.addWidget(self.entry)
        layout.addWidget(self.unit)
        layout.addWidget(self.plus)
        spin.installEventFilter(self)
        spin.valueChanged.connect(self.refresh)
        self.refresh()

    def step_button(self, name, action):
        button = QToolButton()
        button.setObjectName("numberStep")
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.setFixedSize(32, 30)
        button.setIconSize(QSize(15, 15))
        button.setAutoRepeat(True)
        button.clicked.connect(action)
        return button

    def refresh(self):
        enabled = self.spin.isEnabled()
        current = str(self.spin.value())
        if self.entry.text() != current:
            self.entry.setText(current)
        self.entry.setEnabled(enabled)
        self.unit.setEnabled(enabled)
        self.minus.setEnabled(enabled and self.spin.value() > self.spin.minimum())
        self.plus.setEnabled(enabled and self.spin.value() < self.spin.maximum())
        if self.property("fixed") != enabled:
            self.setProperty("fixed", enabled)
            self.style().unpolish(self)
            self.style().polish(self)

    def apply_input(self, text):
        if self.entry.hasAcceptableInput():
            self.spin.setValue(int(text))

    def eventFilter(self, receiver, event):
        if receiver is self.spin and event.type() == QEvent.Type.EnabledChange:
            self.refresh()
        if receiver is self.entry:
            if event.type() == QEvent.Type.FocusOut:
                self.refresh()
            if event.type() == QEvent.Type.KeyPress:
                key = event.key()
                if key == Qt.Key.Key_Up:
                    self.spin.stepUp()
                    return True
                if key == Qt.Key.Key_Down:
                    self.spin.stepDown()
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.refresh()
                    return True
        return super().eventFilter(receiver, event)

    def set_icons(self, icons):
        self.minus.setIcon(QIcon(icons["minus"]))
        self.plus.setIcon(QIcon(icons["plus"]))
