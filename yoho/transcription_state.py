"""Transcription progress and the status above a restored transcript."""
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from .progress import completed_window_indices
from .workbench_theme import BRAND_DIR


@lru_cache(maxsize=2)
def artwork(theme):
    sheet = QPixmap(str(BRAND_DIR / 'transcription-states.png'))
    width, height = sheet.width() // 2, sheet.height() // 2
    return sheet.copy(width if theme == 'dark' else 0, 0, width, height)


class RingRow(QWidget):
    """Paint a moving arc for the active window and a check for saved windows."""

    step = 36

    def __init__(self, numbered):
        super().__init__()
        self.numbered = numbered
        self.numbers = (None,)
        self.completed = set()
        self.active = None
        self.theme = 'light'
        self.angle = 0
        self.setFixedHeight(51 if numbered else 35)
        self.clock = QTimer(self, interval=55)
        self.clock.timeout.connect(self.advance)

    def set_progress(self, theme, numbers, completed, *, indeterminate):
        self.theme = theme
        self.numbers = (None,) if indeterminate else numbers
        self.completed = completed
        self.active = next((index for index in self.numbers if index not in completed), None)
        self.setMinimumWidth(len(self.numbers) * self.step)
        self.sync_animation()
        self.update()

    def sync_animation(self):
        moving = self.isVisible() and (self.numbers == (None,) or self.active is not None)
        if moving and not self.clock.isActive():
            self.clock.start()
        elif not moving:
            self.clock.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_animation()

    def hideEvent(self, event):
        self.clock.stop()
        super().hideEvent(event)

    def advance(self):
        self.angle = (self.angle + 19) % 360
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track, fill = ('#435574', '#79B9FF') if self.theme == 'dark' else ('#DDC2A9', '#E87820')
        left = (self.width() - len(self.numbers) * self.step) / 2
        for column, number in enumerate(self.numbers):
            x = left + self.step * (column + .5)
            ring = QRectF(x - 11, 5, 22, 22)
            if number in self.completed:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(fill))
                painter.drawEllipse(ring)
                tick = QPainterPath(QPointF(x - 5, 16))
                tick.lineTo(x - 1.5, 19.5)
                tick.lineTo(x + 5.5, 12.5)
                painter.setPen(QPen(QColor('#142039' if self.theme == 'dark' else '#FFFFFF'), 2,
                                    Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                    Qt.PenJoinStyle.RoundJoin))
                painter.drawPath(tick)
            else:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(track), 2))
                painter.drawEllipse(ring)
                if number == self.active:
                    painter.setPen(QPen(QColor(fill), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    painter.drawArc(ring, self.angle * 16, 120 * 16)
            if self.numbered and number is not None:
                painter.setPen(self.palette().text().color())
                painter.drawText(QRectF(x - 16, 30, 32, 18), Qt.AlignmentFlag.AlignCenter, str(number + 1))


class ChunkRings(QScrollArea):
    def __init__(self, numbered=False):
        super().__init__()
        self.row = RingRow(numbered)
        self.setWidget(self.row)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.row.height())
        self.setMinimumWidth(92)
        self.setStyleSheet('QScrollArea {background:transparent;}')
        self.viewport().setAutoFillBackground(False)
        self.row.setAutoFillBackground(False)
        self.horizontalScrollBar().rangeChanged.connect(self.fit_scrollbar)

    def fit_scrollbar(self, _minimum, maximum):
        scrollbar = self.horizontalScrollBar()
        self.setFixedHeight(self.row.height() + (scrollbar.sizeHint().height() if maximum else 0))
        self.reveal_active()

    def reveal_active(self):
        if self.horizontalScrollBar().maximum() and self.row.active is not None:
            x = self.row.numbers.index(self.row.active) * self.row.step + self.row.step // 2
            self.ensureVisible(x, 14, self.row.step, 0)

    def set_progress(self, data, theme, first_window=0):
        total = len(data.get('windows') or ())
        completed = completed_window_indices(data)
        previous = self.row.active
        self.row.set_progress(theme, tuple(range(first_window, total)), completed, indeterminate=total <= 1)
        if not self.row.numbered:
            self.setFixedWidth(min(480, max(96, self.row.minimumWidth())))
        if self.row.active != previous:
            QTimer.singleShot(0, self, self.reveal_active)
        self.setAccessibleName(
            f'전체 {total}구간 중 {len(completed)}구간 완료' if total > 1 else '녹음 전체 처리 중')
        return len(completed), total


class TranscriptionState(QFrame):
    def __init__(self, stop):
        super().__init__()
        self.setObjectName('transcriptionState')
        self.setAccessibleName('축어록 처리 상태')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(5)
        layout.addStretch(1)
        self.picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.picture)
        self.heading = QLabel('전사 중', alignment=Qt.AlignmentFlag.AlignCenter)
        self.heading.setStyleSheet('font-size:24px;font-weight:700;')
        layout.addWidget(self.heading)
        self.rings = ChunkRings()
        layout.addWidget(self.rings, 0, Qt.AlignmentFlag.AlignHCenter)
        self.detail = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        layout.addWidget(self.detail)
        self.note = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        layout.addWidget(self.note)
        self.stop = QPushButton('중단')
        self.stop.setObjectName('stopButton')
        self.stop.clicked.connect(stop)
        layout.addWidget(self.stop, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(2)
        self.view = None

    def update_state(self, theme, compact, data, *, stopping=False, note=''):
        view = theme, compact
        if view != self.view:
            self.view = view
            size = 145 if compact else 228
            self.picture.setPixmap(artwork(theme).scaled(
                size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            bg, edge = ('#141B2F', '#2C3B5C') if theme == 'dark' else ('#FFFAF6', '#EFDFD4')
            self.setStyleSheet(
                f'QFrame#transcriptionState {{background:{bg};border:1px solid {edge};border-radius:14px;}}')
        completed, total = self.rings.set_progress(data, theme)
        self.detail.setText(f'{completed}/{total} 구간 완료' if total > 1 else '녹음 전체 처리 중')
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.stop.setText('중단 중…' if stopping else '중단')
        self.stop.setEnabled(not stopping)


class ResumeStrip(QFrame):
    def __init__(self, resume, stop):
        super().__init__()
        self.setObjectName('notice')
        self.setAccessibleName('저장된 전사 상태')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 7, 12, 7)
        left = QVBoxLayout()
        left.setSpacing(2)
        self.heading = QLabel()
        self.heading.setStyleSheet('font-weight:700;')
        self.detail = QLabel(wordWrap=True)
        left.addWidget(self.heading)
        left.addWidget(self.detail)
        layout.addLayout(left, 1)
        self.rings = ChunkRings(numbered=True)
        self.rings.setMaximumWidth(430)
        layout.addWidget(self.rings, 1)
        self.resume = QPushButton('전사 이어서')
        self.resume.setObjectName('previewPrimary')
        self.resume.clicked.connect(resume)
        layout.addWidget(self.resume)
        self.stop = QPushButton('중단')
        self.stop.setObjectName('stopButton')
        self.stop.clicked.connect(stop)
        layout.addWidget(self.stop)
        self.hide()

    def show_saved(self, heading, detail, *, resumable, enabled):
        self.heading.setText(heading)
        self.detail.setText(detail)
        self.rings.hide()
        self.stop.hide()
        self.resume.setVisible(resumable)
        self.resume.setEnabled(enabled)
        self.show()

    def show_running(self, data, theme, first_window, *, stopping, note=''):
        self.heading.setText('중단 중…' if stopping else '이어서 전사 중')
        completed, total = self.rings.set_progress(data, theme, first_window)
        detail = f'전체 {completed}/{total} 구간 완료' if total > 1 else '저장한 지점부터 처리 중'
        self.detail.setText(f'{detail} · {note}' if note else detail)
        self.rings.show()
        self.resume.hide()
        self.stop.setText('중단 중…' if stopping else '중단')
        self.stop.setEnabled(not stopping)
        self.stop.show()
        self.show()
