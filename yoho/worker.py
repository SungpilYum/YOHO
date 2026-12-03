from threading import Event
from PySide6.QtCore import QThread, Signal
from . import engine

class Worker(QThread):
    status = Signal(str)
    progress = Signal(int)
    speaker_progress = Signal(str, int)
    execution = Signal(str, str, str)
    result = Signal(object)
    error = Signal(str)
    partial = Signal(object)
    cancelled = Signal()

    def __init__(self, action, parent=None, context=None):
        super().__init__(parent)
        self.action = action
        self.cancel = Event()
        self.context = context or {}

    def publish(self, doc):
        from copy import deepcopy
        self.partial.emit(deepcopy(doc))

    def run(self):
        try:
            self.result.emit(self.action(self))
        except engine.Cancelled:
            self.cancelled.emit()
            self.status.emit("분석을 취소했습니다. 화면에 완성된 구간과 수정 내용은 유지됩니다.")
        except Exception as exc:
            from .diagnostics import record_error
            record_error(exc, self.context)
            self.error.emit(f"{type(exc).__name__}: {exc}")
