"""Transcription progress and the status above a restored transcript."""
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from .progress import clock_text, completed_window_indices, length
from .workbench_theme import BRAND_DIR


@lru_cache(maxsize=2)
def artwork(theme):
    sheet = QPixmap(str(BRAND_DIR / 'transcription-states.png'))
    width, height = sheet.width() // 2, sheet.height() // 2
    return sheet.copy(width if theme == 'dark' else 0, 0, width, height)


class RingRow(QWidget):
    """Paint a moving arc for the active window and a check for saved windows."""

    step = 36
    selected = Signal(int)

    def __init__(self, numbered, selectable):
        super().__init__()
        self.numbered = numbered
        self.selectable = selectable
        self.selection = None
        self.numbers = (None,)
        self.completed = set()
        self.empty = set()
        self.active = None
        self.theme = 'light'
        self.angle = 0
        self.setFixedHeight(51 if numbered else 35)
        self.clock = QTimer(self, interval=55)
        self.clock.timeout.connect(self.advance)
        if selectable:
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.setAccessibleName('구간 선택')

    def set_progress(self, theme, numbers, completed, *, indeterminate, empty=()):
        self.theme = theme
        self.numbers = (None,) if indeterminate else numbers
        self.completed = completed
        self.empty = set(empty)
        self.active = next((index for index in self.numbers if index not in completed), None)
        if self.selection not in self.numbers:
            self.selection = None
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

    def select(self, index):
        self.selection = index
        self.selected.emit(index)
        self.update()

    def mousePressEvent(self, event):
        left = (self.width() - len(self.numbers) * self.step) / 2
        column = int((event.position().x() - left) // self.step)
        if (self.selectable and event.button() == Qt.MouseButton.LeftButton
                and 0 <= column < len(self.numbers) and self.numbers[column] is not None):
            self.select(self.numbers[column])
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if (self.selectable and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right)
                and self.numbers and self.numbers[0] is not None):
            index = self.selection if self.selection is not None else self.active
            position = self.numbers.index(index) if index is not None else 0
            step = -1 if event.key() == Qt.Key.Key_Left else 1
            self.select(self.numbers[max(0, min(len(self.numbers) - 1, position + step))])
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track, fill = ('#435574', '#79B9FF') if self.theme == 'dark' else ('#DDC2A9', '#E87820')
        left = (self.width() - len(self.numbers) * self.step) / 2
        for column, number in enumerate(self.numbers):
            x = left + self.step * (column + .5)
            ring = QRectF(x - 11, 5, 22, 22)
            if number is not None and number == self.selection:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(fill), 1))
                painter.drawEllipse(ring.adjusted(-3, -3, 3, 3))
            if number in self.empty:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor('#EF6B65'), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawEllipse(ring)
                painter.drawLine(QPointF(x, 11), QPointF(x, 16))
                painter.drawPoint(QPointF(x, 20))
            elif number in self.completed:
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
    def __init__(self, numbered=False, selectable=False):
        super().__init__()
        self.row = RingRow(numbered, selectable)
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

    def set_progress(self, data, theme, first_window=0, *, max_width=480):
        total = len(data.get('windows') or ())
        completed = completed_window_indices(data)
        previous = self.row.active
        empty = set(data.get('empty_windows') or ()) & completed
        self.row.set_progress(theme, tuple(range(first_window, total)), completed,
                              indeterminate=total <= 1 and not empty, empty=empty)
        if not self.row.numbered:
            self.setFixedWidth(min(max_width, max(64, self.row.minimumWidth())))
        if self.row.active != previous:
            QTimer.singleShot(0, self, self.reveal_active)
        self.setAccessibleName(
            f'전체 {total}구간 중 {len(completed)}구간 완료' if total > 1 else '녹음 전체 처리 중')
        return len(completed), total


class TranscriptionState(QFrame):
    def __init__(self, stop, show_transcript):
        super().__init__()
        self.setObjectName('transcriptionState')
        self.setAccessibleName('축어록 처리 상태')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 10)
        layout.setSpacing(5)
        body = QWidget()
        body.setObjectName('transcriptionBodyContents')
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll = QScrollArea()
        scroll.setObjectName('transcriptionBody')
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setObjectName('transcriptionViewport')
        scroll.setWidget(body)
        scroll.setMinimumHeight(44)
        layout.addWidget(scroll, 1)
        self.picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        body_layout.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        self.information = QGridLayout()
        self.information.setSpacing(4)
        body_layout.addLayout(self.information)
        self.heading = QLabel('전사 중', alignment=Qt.AlignmentFlag.AlignCenter)
        self.model_device = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.rings = ChunkRings(selectable=True)
        self.rings.row.selected.connect(self.update_window_detail)
        self.detail = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        self.coverage = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.window_detail = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        self.note = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        self.current_stage = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        self.current_stage.setAccessibleName('현재 작업')
        self.empty_notice = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
        self.empty_notice.hide()
        self.details_toggle = QPushButton('상세히 보기')
        self.details_toggle.setObjectName('plain')
        self.details_toggle.setCheckable(True)
        self.details_toggle.toggled.connect(self.set_details_open)
        self.details_panel = QWidget()
        details_layout = QVBoxLayout(self.details_panel)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(2)
        for detail in (self.model_device, self.detail, self.coverage, self.window_detail, self.note):
            details_layout.addWidget(detail)
        for row, widget in enumerate((self.heading, self.rings, self.current_stage, self.empty_notice,
                                      self.details_toggle, self.details_panel)):
            self.information.addWidget(widget, row, 0, 1, 1, Qt.AlignmentFlag.AlignHCenter)
        self.details_panel.hide()
        self.stop = QPushButton('중단')
        self.stop.setObjectName('stopButton')
        self.stop.clicked.connect(stop)
        self.show_transcript = QPushButton('완료된 구간 보기')
        self.show_transcript.setObjectName('previewPrimary')
        self.show_transcript.clicked.connect(show_transcript)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self.show_transcript)
        actions.addWidget(self.stop)
        actions.addStretch()
        layout.addLayout(actions)
        self.view = None
        self.data = {}
        self.stage = ''

    def set_details_open(self, opened):
        self.details_panel.setVisible(opened)
        self.details_toggle.setText('상세 정보 접기' if opened else '상세히 보기')

    def update_state(self, theme, compact, data, *, first_window=0, resuming=False, stopping=False,
                     note='', stage='', model_device='', show_enabled=False):
        view = theme, compact
        if view != self.view:
            self.view = view
            size = 78 if compact else 150
            self.heading.setStyleSheet(f'font-size:{18 if compact else 24}px;font-weight:700;')
            self.picture.setPixmap(artwork(theme).scaled(
                size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            bg, edge = ('#141B2F', '#2C3B5C') if theme == 'dark' else ('#FFFAF6', '#EFDFD4')
            self.setStyleSheet(
                f'QFrame#transcriptionState {{background:{bg};border:1px solid {edge};border-radius:14px;}} '
                f'QScrollArea#transcriptionBody, QWidget#transcriptionViewport, QWidget#transcriptionBodyContents '
                f'{{background:{bg};}}')
        self.data = data
        self.stage = stage
        self.heading.setText('화자 연결 중' if data.get('asr_complete') else '이어서 전사 중' if resuming else '전사 중')
        self.current_stage.setText('안전하게 중단하는 중…' if stopping else stage or '녹음 준비 중…')
        completed, total = self.rings.set_progress(data, theme, first_window, max_width=216 if compact else 480)
        empty = len(self.rings.row.empty)
        self.empty_notice.setText(f'대사를 읽지 못한 구간 {empty}개' if empty and show_enabled
                                  else f'대사를 읽지 못한 구간 {empty}개 · 표시할 대사를 기다리는 중' if empty
                                  else '아직 저장된 대사가 없습니다.' if completed and not show_enabled else '')
        self.empty_notice.setVisible(bool(self.empty_notice.text()))
        self.detail.setText('전사 완료' if data.get('asr_complete') else
                            f'나눠서 처리 중 · {completed}/{total} 구간 완료' if total > 1 else '녹음 전체 처리 중')
        windows = data.get('windows') or ()
        duration = data.get('duration', 0)
        done = length(windows[index] for index in completed_window_indices(data)) if windows else data.get('until', 0)
        self.coverage.setText(f'{clock_text(done)} / {clock_text(duration)} 저장됨' if duration else '')
        self.coverage.setVisible(bool(duration))
        self.model_device.setText(model_device)
        self.model_device.setVisible(bool(model_device))
        self.update_window_detail()
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.stop.setText('중단 중…' if stopping else '중단')
        self.stop.setEnabled(not stopping)
        self.show_transcript.setEnabled(show_enabled)
        self.show_transcript.setToolTip('저장된 대사가 생기면 열 수 있습니다.' if not show_enabled else '')

    def update_window_detail(self, _selected=None):
        windows = self.data.get('windows') or ()
        row = self.rings.row
        index = row.selection if row.selection is not None else row.active
        detail = self.stage
        if index is not None and index < len(windows):
            start, end = windows[index]
            if index in row.empty:
                detail = '대사를 읽지 못함'
            elif index in row.completed:
                detail = '저장됨'
            elif index != row.active:
                detail = '대기 중'
            detail = f'{index + 1}번 구간  {clock_text(start)}–{clock_text(end)} · {detail or "처리 중"}'
        self.window_detail.setText(detail)
        self.window_detail.setVisible(bool(detail))


class ResumeStrip(QFrame):
    def __init__(self, resume, stop, show_progress):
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
        self.show_progress = QPushButton('진행 화면 보기')
        self.show_progress.clicked.connect(show_progress)
        layout.addWidget(self.show_progress)
        self.stop = QPushButton('중단')
        self.stop.setObjectName('stopButton')
        self.stop.clicked.connect(stop)
        layout.addWidget(self.stop)
        self.hide()

    def show_saved(self, heading, detail, *, resumable, enabled):
        self.heading.setText(heading)
        self.detail.setText(detail)
        self.rings.hide()
        self.show_progress.hide()
        self.stop.hide()
        self.resume.setVisible(resumable)
        self.resume.setEnabled(enabled)
        self.show()

    def show_running(self, data, theme, first_window, *, stopping, resuming):
        self.heading.setText('중단 중…' if stopping else '화자 연결 중' if data.get('asr_complete')
                             else '이어서 전사 중' if resuming else '전사 중')
        completed, total = self.rings.set_progress(data, theme, first_window)
        detail = '전사 완료' if data.get('asr_complete') else (
            f'전체 {completed}/{total} 구간 완료' if total > 1 else '완료된 대사까지 표시 중')
        self.detail.setText(detail)
        self.rings.show()
        self.resume.hide()
        self.show_progress.show()
        self.stop.setText('중단 중…' if stopping else '중단')
        self.stop.setEnabled(not stopping)
        self.stop.show()
        self.show()
