"""Illustrated state in the transcript pane while the table is hidden."""
from functools import lru_cache

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from .domain import timestamp
from .workbench_theme import BRAND_DIR


@lru_cache(maxsize=4)
def artwork(recovered, theme):
    sheet = QPixmap(str(BRAND_DIR / 'transcription-states.png'))
    w, h = sheet.width() // 2, sheet.height() // 2
    return sheet.copy(w if theme == 'dark' else 0, h if recovered else 0, w, h)


class TranscriptionState(QFrame):
    def __init__(self, stop, open_recovered, close_recovered, parent=None):
        super().__init__(parent)
        self.setObjectName('transcriptionState')
        self.setAccessibleName('축어록 처리 상태')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(5)
        layout.addStretch(1)
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.picture)
        self.heading = QLabel()
        self.heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.heading.setStyleSheet('font-size: 24px; font-weight: 700;')
        layout.addWidget(self.heading)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.detail)
        self.actions = QStackedWidget()
        self.stop = QPushButton('중단')
        self.stop.setObjectName('stopButton')
        self.stop.clicked.connect(stop)
        self.actions.addWidget(self.row(self.stop))
        open_button = QPushButton('복구본 열기')
        open_button.setObjectName('previewPrimary')
        open_button.clicked.connect(open_recovered)
        close_button = QPushButton('닫기')
        close_button.clicked.connect(close_recovered)
        self.actions.addWidget(self.row(open_button, close_button))
        layout.addWidget(self.actions)
        layout.addStretch(2)
        self.view = None

    @staticmethod
    def row(*buttons):
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 5, 0, 0)
        layout.addStretch()
        for button in buttons:
            layout.addWidget(button)
        layout.addStretch()
        return widget

    def update_state(self, recovered, theme, compact, *, until=0, stopping=False, note=''):
        view = recovered, theme, compact
        if view != self.view:
            self.view = view
            size = 145 if compact else 228
            self.picture.setPixmap(artwork(recovered, theme).scaled(
                size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            bg, edge = ('#141B2F', '#2C3B5C') if theme == 'dark' else ('#FFFAF6', '#EFDFD4')
            self.setStyleSheet(f'QFrame#transcriptionState {{background:{bg};border:1px solid {edge};border-radius:14px;}}')
        self.heading.setText('복구된 축어록' if recovered else '전사 중')
        time = timestamp(until).split('.')[0].removeprefix('00:')
        self.detail.setText(f'저장된 구간 {time}' if recovered else note)
        self.detail.setVisible(recovered or bool(note))
        self.actions.setCurrentIndex(int(recovered))
        self.stop.setText('중단 중…' if stopping else '중단')
        self.stop.setEnabled(not stopping)
