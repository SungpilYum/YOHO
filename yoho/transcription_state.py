"""Shared progress views for the illustrated screen and the transcript editor."""
from functools import lru_cache

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .moss_presets import MOSS_PRESETS
from .progress import clock_text, completed_window_indices, length
from .workbench_theme import BRAND_DIR, PALETTES


def progress_heading(data, stage, stopping):
    if stopping:
        return '중단 중'
    if data.get('asr_complete') and not data.get('complete'):
        return '화자 연결 중'
    if '저장 중' in stage:
        return '저장 중'
    if not stage or any(word in stage for word in ('준비 중', '읽는 중', '불러오는 중')):
        return '녹음 준비 중'
    return '전사 중'


def window_progress_text(data):
    total = len(data.get('windows') or ())
    if total <= 1:
        return ''
    completed = completed_window_indices(data)
    active = next((index for index in range(total) if index not in completed), None)
    if data.get('signature', {}).get('engine') in MOSS_PRESETS:
        if active is None:
            return f'구간 {total}/{total} · 100% 완료'
        current = data.get('moss_window_progress') or {}
        percent = current.get('percent', 0) if current.get('index') == active else 0
        return f'구간 {active + 1}/{total} · 현재 구간 {percent}%'
    text = f'전체 {total}구간 중 {len(completed)}구간 완료'
    if not data.get('asr_complete'):
        if active is not None:
            text += f' · {active + 1}번 구간 처리 중'
    return text


def whole_moss_progress_text(data):
    engine = data.get('signature', {}).get('engine')
    windows = data.get('windows') or ()
    duration = data.get('duration', 0)
    if engine not in MOSS_PRESETS or len(windows) != 1 or duration <= 0:
        return ''
    if completed_window_indices(data):
        return f'전사 위치 · 100% · {clock_text(duration)} / {clock_text(duration)}'
    # A draft's until is the last valid time marker emitted by MOSS. The
    # committed until is also used by recovery, so it cannot measure a retry.
    position = min(duration, max(0, data.get('until', 0))) if data.get('draft_ids') else 0
    if not position:
        return '전사 위치 · 첫 시간표시 대기 중'
    percent = min(99, int(position / duration * 100))
    return f'전사 위치 · {percent}% · {clock_text(position)} / {clock_text(duration)}'


def parallel_progress_text(data):
    progress = data.get('parallel_progress')
    if not progress:
        return ''
    if progress['phase'] == 'clustering':
        return '전체 화자 연결 확정 중…'
    done, total = progress['done'], progress['total']
    if not total:
        return '화자 분석 · 대사 대기 중'
    if done == total:
        return f'화자 분석 · 현재까지 {total}줄 완료'
    return f'화자 분석 · 이번 작업 {total}줄 중 {done + 1}번째'


def full_speaker_progress_text(stage, percent):
    if stage in ('cached', 'complete'):
        return '전체 화자 분석 · 100% 완료'
    if stage == 'analyze' and percent >= 0:
        return f'전체 화자 분석 · {percent}%'
    return '전체 화자 분석 · 모델 준비 중' if stage == 'prepare' else '전체 화자 분석 · 대기 중'


@lru_cache(maxsize=2)
def artwork(theme):
    source = QImage(str(BRAND_DIR / 'ink-wave.png'))
    ink = QColor(PALETTES[theme]['accent'])
    # Convert the approved drawing's paper and ink to coverage. The same strokes
    # then sit directly on the splash or progress card in either theme.
    mask = source.convertToFormat(QImage.Format.Format_Grayscale8)
    mask.reinterpretAsFormat(QImage.Format.Format_Indexed8)
    ramp = []
    for level in range(256):
        ink.setAlpha(round(255 * max(0, min(1, (245 - level) / 205))))
        ramp.append(ink.rgba())
    mask.setColorTable(ramp)
    return QPixmap.fromImage(mask)


class ActivityRing(QWidget):
    def __init__(self, size=32):
        super().__init__()
        self.setFixedSize(size, size)
        self.setAccessibleName('작업 진행 중')
        self.theme = 'light'
        self.angle = 0
        self.clock = QTimer(self, interval=55)
        self.clock.timeout.connect(self.advance)

    def set_theme(self, theme):
        if self.theme != theme:
            self.theme = theme
            self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.clock.start()

    def hideEvent(self, event):
        self.clock.stop()
        super().hideEvent(event)

    def advance(self):
        self.angle = (self.angle + 19) % 360
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = PALETTES[self.theme]
        track, fill = colors['track'], colors['accent']
        ring = QRectF(self.rect()).adjusted(4.5, 4.5, -4.5, -4.5)
        painter.setPen(QPen(QColor(track), 2))
        painter.drawEllipse(ring)
        painter.setPen(QPen(QColor(fill), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(ring, self.angle * 16, 120 * 16)


class ProgressDetails(QWidget):
    def __init__(self, *, centered=False):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        horizontal = Qt.AlignmentFlag.AlignHCenter if centered else Qt.AlignmentFlag.AlignLeft
        alignment = horizontal | Qt.AlignmentFlag.AlignVCenter
        self.lines = [QLabel(alignment=alignment, wordWrap=True) for _ in range(7)]
        (self.model_device, self.speaker_device, self.windows, self.coverage,
         self.stage, self.speaker_progress, self.notes) = self.lines
        for line in self.lines:
            layout.addWidget(line)

    def update_progress(self, data, *, stage='', note='', model_device='', speaker_device='', full_speaker_progress=''):
        windows = data.get('windows') or ()
        completed = completed_window_indices(data)
        duration = data.get('duration', 0)
        saved = length(windows[index] for index in completed) if windows else data.get('until', 0)
        coverage = ''
        if duration:
            coverage = (f'녹음 길이 · {clock_text(duration)}' if len(windows) == 1 and not completed else
                        f'저장된 음성 · {clock_text(min(saved, duration))} / {clock_text(duration)}')
        empty = {index for index in data.get('empty_windows', ()) if type(index) is int and 0 <= index < len(windows)}
        issue = f'대사를 읽지 못한 구간 {len(empty)}개' if empty else ''
        notes = ' · '.join(filter(None, (note, issue)))
        values = (model_device, speaker_device, window_progress_text(data) or whole_moss_progress_text(data), coverage, stage,
                  full_speaker_progress or parallel_progress_text(data), notes)
        for line, value in zip(self.lines, values):
            line.setText(value)
            line.setVisible(bool(value))


def details_button(panel):
    button = QPushButton('상세히 보기')
    button.setObjectName('plain')
    button.setCheckable(True)

    def toggle(opened):
        panel.setVisible(opened)
        button.setText('상세 정보 접기' if opened else '상세히 보기')

    button.toggled.connect(toggle)
    panel.hide()
    return button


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
        self.body_layout = QVBoxLayout(body)
        scroll = QScrollArea()
        scroll.setObjectName('transcriptionBody')
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setObjectName('transcriptionViewport')
        scroll.setWidget(body)
        scroll.setMinimumHeight(44)
        layout.addWidget(scroll, 1)
        self.ring = ActivityRing(23)
        self.picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.heading = QLabel('녹음 준비 중', alignment=Qt.AlignmentFlag.AlignCenter)
        self.heading.setAccessibleName('현재 작업')
        self.heading_row = QWidget()
        heading_layout = QHBoxLayout(self.heading_row)
        heading_layout.setContentsMargins(0, 0, 0, 0)
        heading_layout.setSpacing(6)
        heading_layout.addWidget(self.heading)
        heading_layout.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignVCenter)
        self.details_panel = ProgressDetails(centered=True)
        self.details_toggle = details_button(self.details_panel)
        self.details_toggle.setMinimumWidth(192)
        self.body_layout.addStretch(1)
        for widget in (self.picture, self.heading_row, self.details_toggle):
            self.body_layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
        self.body_layout.addWidget(self.details_panel)
        self.body_layout.addStretch(1)
        self.stop = QPushButton('중단')
        self.stop.setObjectName('stopButton')
        self.stop.clicked.connect(stop)
        self.show_transcript = QPushButton('대사 보기')
        self.show_transcript.setObjectName('previewPrimary')
        self.show_transcript.clicked.connect(show_transcript)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self.show_transcript)
        actions.addWidget(self.stop)
        actions.addStretch()
        layout.addLayout(actions)
        self.view = None

    def update_state(self, theme, compact, data, *, stopping=False, show_enabled=False, **details):
        view = theme, compact
        if view != self.view:
            self.view = view
            size = 101 if compact else 195
            self.body_layout.setContentsMargins(12 if compact else 24, 6 if compact else 12,
                                                12 if compact else 24, 6 if compact else 12)
            self.body_layout.setSpacing(4 if compact else 8)
            self.heading.setStyleSheet(f'font-size:{18 if compact else 24}px;font-weight:700;')
            self.picture.setPixmap(artwork(theme).scaled(
                size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            bg, edge = PALETTES[theme]['surface'], PALETTES[theme]['line']
            self.setStyleSheet(
                f'QFrame#transcriptionState {{background:{bg};border:1px solid {edge};border-radius:14px;}} '
                f'QScrollArea#transcriptionBody, QWidget#transcriptionViewport, QWidget#transcriptionBodyContents '
                f'{{background:{bg};}}')
        self.ring.set_theme(theme)
        self.heading.setText(progress_heading(data, details.get('stage', ''), stopping))
        self.details_panel.update_progress(data, **details)
        self.stop.setText('중단 중' if stopping else '중단')
        self.stop.setEnabled(not stopping)
        self.show_transcript.setEnabled(show_enabled)
        self.show_transcript.setToolTip('저장된 대사가 생기면 열 수 있습니다.' if not show_enabled else '')


class ResumeStrip(QFrame):
    def __init__(self, resume, stop, show_progress):
        super().__init__()
        self.setObjectName('notice')
        self.setAccessibleName('저장된 전사 상태')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 7, 12, 7)
        header = QHBoxLayout()
        self.ring = ActivityRing()
        header.addWidget(self.ring)
        left = QVBoxLayout()
        left.setSpacing(2)
        self.heading = QLabel()
        self.heading.setStyleSheet('font-weight:700;')
        self.detail = QLabel(wordWrap=True)
        left.addWidget(self.heading)
        left.addWidget(self.detail)
        header.addLayout(left, 1)
        self.details_panel = ProgressDetails()
        self.details_toggle = details_button(self.details_panel)
        header.addWidget(self.details_toggle)
        self.resume = QPushButton('전사 이어서')
        self.resume.setObjectName('previewPrimary')
        self.resume.clicked.connect(resume)
        header.addWidget(self.resume)
        self.show_progress = QPushButton('진행 화면 보기')
        self.show_progress.clicked.connect(show_progress)
        header.addWidget(self.show_progress)
        self.stop = QPushButton('중단')
        self.stop.setObjectName('stopButton')
        self.stop.clicked.connect(stop)
        header.addWidget(self.stop)
        layout.addLayout(header)
        layout.addWidget(self.details_panel)
        self.hide()

    def show_saved(self, heading, detail, *, resumable, enabled):
        self.heading.setText(heading)
        self.detail.setText(detail)
        self.detail.show()
        self.ring.hide()
        self.show_progress.hide()
        self.details_toggle.hide()
        self.details_panel.hide()
        self.stop.hide()
        self.resume.setVisible(resumable)
        self.resume.setEnabled(enabled)
        self.show()

    def show_running(self, data, theme, *, stopping, **details):
        self.heading.setText(progress_heading(data, details.get('stage', ''), stopping))
        self.detail.hide()
        self.ring.set_theme(theme)
        self.ring.show()
        self.details_panel.update_progress(data, **details)
        self.details_toggle.show()
        self.details_panel.setVisible(self.details_toggle.isChecked())
        self.resume.hide()
        self.show_progress.show()
        self.stop.setText('중단 중' if stopping else '중단')
        self.stop.setEnabled(not stopping)
        self.stop.show()
        self.show()
