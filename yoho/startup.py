"""Show real preparation milestones before the full editor opens."""
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from .resident import WarmupWorker
from .workbench_theme import PALETTES, brand_logo


class StartupDialog(QDialog):
    def __init__(self, service, engine, *, theme="light"):
        super().__init__()
        self.setWindowTitle('YOHO Full')
        self.setObjectName("startupWindow")
        colors = PALETTES[theme]
        self.setStyleSheet(f"QDialog#startupWindow {{background:{colors['window']};}}")
        self.setFixedWidth(420)
        self.closing = False
        self.prepared = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(12)
        self.logo = QLabel("YOHO Full")
        self.logo.setAccessibleName("YOHO Full")
        self.logo.setStyleSheet("font-size:26px;font-weight:700;")
        logo = brand_logo(theme, icon_size=64, wordmark_height=46)
        if not logo.isNull():
            self.logo.setPixmap(logo)
        layout.addWidget(self.logo, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.detail = QLabel('들을 준비를 하고 있어요')
        self.detail.setStyleSheet("font-size:17px;font-weight:700;")
        self.detail.setWordWrap(True)
        caption = QHBoxLayout()
        caption.addWidget(self.detail, 1)
        self.percent = QLabel('100%')
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.percent.setMinimumWidth(self.percent.sizeHint().width() + 2)
        self.percent.setText('0%')
        caption.addWidget(self.percent)
        layout.addLayout(caption)
        self.bar = QProgressBar()
        self.bar.setAccessibleName('시작 준비')
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        fill = colors['icon2'] if theme == 'dark' else colors['transcript']
        self.bar.setStyleSheet(
            f"QProgressBar {{background:{colors['track']};border:0;border-radius:5px;min-height:10px;max-height:10px;}}"
            f"QProgressBar::chunk {{background:{fill};border-radius:5px;}}"
        )
        layout.addWidget(self.bar)
        self.exit_button = QPushButton('종료')
        self.exit_button.setObjectName('stopButton')
        self.exit_button.clicked.connect(self.reject)
        layout.addWidget(self.exit_button)
        self.worker = WarmupWorker(service, engine, self)
        self.worker.stage.connect(self.update_stage)
        self.worker.ready.connect(self.preparation_done)
        self.worker.error.connect(self.preparation_failed)
        self.worker.finished.connect(self.finish)
        QTimer.singleShot(0, self.worker.start)

    def update_stage(self, value, text):
        if not self.closing:
            self.bar.setValue(value)
            self.percent.setText(f'{self.bar.value()}%')
            self.bar.setToolTip(text)
            self.bar.setAccessibleDescription(text)

    def preparation_done(self, info):
        self.prepared = info
        if not self.closing:
            self.detail.setText('들을 준비가 됐어요!')
            self.update_stage(100, '전사 준비 완료')

    def preparation_failed(self, message):
        if not self.closing:
            self.detail.setText('모델을 준비하지 못했습니다.\n' + message)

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
        else:
            super().reject()
