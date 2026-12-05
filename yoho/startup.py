"""Show real preparation milestones before the full editor opens."""
from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QTimer, Qt
from PySide6.QtWidgets import QDialog, QFrame, QLabel, QProgressBar, QPushButton, QVBoxLayout

from .resident import WarmupWorker
from .job_panel import DEVICE_NAMES, MODEL_NAMES
from .moss_presets import MOSS_MLX_PRESETS
from .transcription_state import artwork
from .workbench_theme import PALETTES, brand_logo


class StartupDialog(QDialog):
    def __init__(self, service, engine, *, theme="light", parent=None):
        super().__init__(parent)
        self.switching = parent is not None
        self.model = MODEL_NAMES.get(engine, engine)
        self.setWindowTitle('모델 준비' if self.switching else 'YOHO Full')
        self.setObjectName("startupWindow")
        colors = PALETTES[theme]
        self.setFixedWidth(490)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(
            f"QDialog#startupWindow {{background:transparent;}}"
            f"QFrame#launchCard {{border-radius:23px;background:{colors['window']};"
            f"border:1px solid {colors['line']};}}"
            f"QFrame#launchCard QLabel {{color:{colors['text']};background:transparent;}}"
        )
        self.closing = False
        self.prepared = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame()
        panel.setObjectName('launchCard')
        outer.addWidget(panel)
        self.content = layout = QVBoxLayout(panel)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(12)
        self.logo = QLabel("YOHO Full")
        self.logo.setAccessibleName("YOHO Full")
        self.logo.setStyleSheet("font-size:26px;font-weight:700;")
        logo = brand_logo(theme, icon_size=55, wordmark_height=36)
        if not logo.isNull():
            self.logo.setPixmap(logo)
        layout.addWidget(self.logo, alignment=Qt.AlignmentFlag.AlignHCenter)
        picture = QLabel()
        picture.setPixmap(artwork(theme).scaled(280, 184, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
        layout.addWidget(picture, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.detail = QLabel('잠깐만요, AI가 새 모델을 깨우고 있어요.' if self.switching else 'AI가 받아 적을 준비 중…')
        self.detail.setStyleSheet('font-size:14px;font-weight:700;')
        self.detail.setWordWrap(True)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.detail)
        self.target_label = QLabel(f'{self.model} 불러오는 중')
        self.target_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.target_label.setStyleSheet(f"font-size:12px;color:{colors['muted']};")
        layout.addWidget(self.target_label)
        self.target_label.setVisible(self.switching)
        self.stage_label = QLabel('모델 파일을 확인하는 중…')
        self.stage_label.setWordWrap(True)
        layout.addWidget(self.stage_label)
        self.stage_label.hide()
        self.bar = QProgressBar()
        self.bar.setAccessibleName('모델 전환 준비' if self.switching else '시작 준비')
        self.bar.setRange(0, 0)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        fill = colors['icon2'] if theme == 'dark' else colors['transcript']
        self.bar.setStyleSheet(
            f"QProgressBar {{background:{colors['track']};border:0;border-radius:5px;min-height:10px;max-height:10px;}}"
            f"QProgressBar::chunk {{background:{fill};border-radius:5px;}}"
        )
        self.progress_animation = QPropertyAnimation(self.bar, b'value', self)
        self.progress_animation.setDuration(135)
        self.progress_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.bar.setFixedWidth(258)
        layout.addWidget(self.bar, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.exit_button = QPushButton('취소' if self.switching else '종료')
        self.exit_button.setObjectName('stopButton')
        self.exit_button.clicked.connect(self.reject)
        layout.addWidget(self.exit_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.exit_button.setVisible(self.switching)
        self.worker = WarmupWorker(service, engine, self)
        self.worker.stage.connect(self.update_stage)
        self.worker.ready.connect(self.preparation_done)
        self.worker.error.connect(self.preparation_failed)
        self.worker.finished.connect(self.finish)
        QTimer.singleShot(0, self.worker.start)

    def update_stage(self, value, text, device=''):
        if not self.closing:
            self.progress_animation.stop()
            self.bar.setRange(0, 100 if value >= 0 else 0)
            if value >= 0:
                if value <= self.bar.value():
                    self.bar.setValue(value)
                else:
                    self.progress_animation.setStartValue(max(0, self.bar.value()))
                    self.progress_animation.setEndValue(value)
                    self.progress_animation.start()
            if device and self.switching:
                self.target_label.setText(f'{self.model} 불러오는 중 · {DEVICE_NAMES.get(device, device)}')
            self.stage_label.setText(text)
            self.bar.setToolTip(text)
            self.bar.setAccessibleDescription(text)

    def preparation_done(self, info):
        self.prepared = info
        if not self.closing:
            if self.switching:
                self.target_label.setText(f'{self.model} 준비 완료')
            self.update_stage(100, '전사 준비 완료')
            self.progress_animation.stop()
            self.bar.setValue(100)

    def preparation_failed(self, message):
        if not self.closing:
            self.detail.setText('모델을 준비하지 못했습니다.')
            self.target_label.hide()
            self.update_stage(0, message)
            self.exit_button.setText('닫기' if self.switching else '종료')
            self.detail.show()
            self.stage_label.show()
            self.exit_button.show()
            if not self.switching and self.worker.key in MOSS_MLX_PRESETS:
                self.fallback_button = QPushButton('호환 MOSS로 계속')
                self.fallback_button.clicked.connect(lambda: self.done(2))
                self.content.insertWidget(self.content.indexOf(self.exit_button), self.fallback_button)

    def finish(self):
        if self.closing:
            super().reject()
        elif self.prepared is not None:
            QTimer.singleShot(150, self, self.accept)

    def reject(self):
        if self.worker.isRunning():
            self.closing = True
            self.worker.requestInterruption()
            self.exit_button.setEnabled(False)
            self.detail.setText('전사 프로세스를 종료하는 중…')
            self.target_label.hide()
        else:
            super().reject()


def ensure_model(parent, service, engine, theme):
    if service is None or service.is_prepared(engine):
        return True
    dialog = StartupDialog(service, engine, theme=theme, parent=parent)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    dialog.deleteLater()
    if accepted:
        service.prewarm_speaker()
    return accepted
