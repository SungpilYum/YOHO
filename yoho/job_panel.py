"""Independent transcript and speaker progress, with elapsed time."""
import time
from PySide6.QtCore import QObject, QTimer, Signal
from .progress import amounts, clock_text
from .moss_presets import MOSS_FULL_SPEAKERS, MOSS_ONLY, MOSS_ONLY_MLX
from .whisper_backend import PARALLEL_PRESET, WPE_PRESET

MODEL_NAMES = {'moss': 'MOSS', 'moss-mlx': 'MOSS · Apple GPU', 'turbo': 'Whisper large-v3-turbo',
               MOSS_ONLY: 'MOSS 단독', MOSS_ONLY_MLX: 'MOSS 단독',
               MOSS_FULL_SPEAKERS: 'MOSS + 전체 화자 분석', 'full-speakers': 'pyannote·ERes2Net',
               PARALLEL_PRESET: 'Whisper Turbo + ER 병렬', WPE_PRESET: 'WPE · Whisper Turbo',
               'wpe-speakers': 'pyannote·ERes2Net'}
DEVICE_NAMES = {'cpu': 'CPU', 'cuda': 'NVIDIA CUDA', 'mps': 'Apple Metal',
                'mlx': 'Apple GPU (MLX)', 'coreml': 'Core ML'}


class JobPanel(QObject):
    speaker_changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.kind = None
        self.started = 0
        self.percent = 0
        self.speaker_stage = None
        self.speaker_percent = 0
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)

    def start(self, kind):
        self.kind = kind
        self.percent = self.speaker_percent = 0
        self.speaker_stage = None
        self.started = time.monotonic()
        self.timer.start()
        self.refresh()

    def progress(self, value):
        if self.kind == 'expressions':
            self.percent = value
            self.refresh()

    def speaker_progress(self, stage, value):
        self.speaker_stage = stage
        if stage == 'prepare':
            self.speaker_percent = 0
        elif value >= 0:
            self.speaker_percent = value
        self.refresh()
        self.speaker_changed.emit()

    def finish(self):
        self.timer.stop()
        self.kind = None
        self.refresh()

    def refresh(self):
        w = self.window
        doc = w.doc
        if doc is None:
            for widget in (w.progress_name, w.progress, w.progress_caption,
                           w.speaker_name, w.speaker_meter, w.speaker_caption, w.timing_caption):
                widget.hide()
            return

        data = doc.resume_data
        duration_hint = 0 if data.get('duration') else w.player.duration() / 1000
        total, covered, _, _ = amounts(doc, duration_hint)
        ratio = (100 if covered >= total else min(99, round(covered / total * 100))) if total else 0
        expressions = self.kind == 'expressions'
        name = '비언어 분석' if expressions else '선택 구간 다시 전사' if self.kind == 'range' else '전사'
        w.progress_name.setText(name)
        w.progress.setAccessibleName(name)
        w.progress_name.show()
        w.progress_caption.show()
        if expressions:
            w.progress_caption.setText(f'{self.percent}%')
        elif total:
            w.progress_caption.setText(f'{clock_text(covered)} / {clock_text(total)} · {ratio}%')
        else:
            w.progress_caption.setText('녹음 길이 확인 중…')
        w.progress.setRange(0, 0 if self.kind == 'range' else 100)
        w.progress.setValue(self.percent if expressions else ratio)
        w.progress.setVisible(bool(total or self.kind))
        if self.kind == 'range':
            w.progress_caption.hide()

        show_speakers = not expressions and self.kind != 'range' and bool(self.kind or data)
        w.speaker_name.setVisible(show_speakers)
        w.speaker_caption.setVisible(show_speakers)
        w.speaker_meter.setVisible(show_speakers)
        if show_speakers:
            self.refresh_speakers(data)

        w.timing_caption.setVisible(bool(self.kind or data))
        if self.kind:
            elapsed = clock_text(time.monotonic() - self.started)
            w.timing_caption.setText(f'이번 실행 경과 {elapsed}')
        elif data.get('complete'):
            w.timing_caption.setText('완료')
        else:
            w.timing_caption.setText('전사 이어서로 저장된 작업을 계속할 수 있습니다.')

    def refresh_speakers(self, data):
        w = self.window
        stage = self.speaker_stage if self.kind else None
        complete = stage == 'complete' or (self.kind != 'speakers' and data.get('complete'))
        if complete:
            label, value = '100%', 100
        elif stage == 'analyze':
            label, value = f'{self.speaker_percent}%', self.speaker_percent
        elif stage == 'apply':
            label, value = '결과 반영 중', self.speaker_percent
        elif stage == 'cached':
            label, value = '저장된 분석 결과 적용 중', 0
        elif stage == 'joint':
            label, value = '전사와 함께 확인 중', 0
        elif stage == 'prepare':
            label, value = '모델 준비 중', 0
        elif stage == 'audio':
            label, value = '완료 구간 읽는 중', 0
        elif not self.kind and data.get('speaker_update_ranges'):
            label, value = '분석한 범위 완료', 100
        else:
            label, value = '대기', 0
        w.speaker_caption.setText(label)
        w.speaker_meter.setRange(0, 100)
        w.speaker_meter.setValue(value)
