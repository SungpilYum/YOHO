"""Decode a compact, local amplitude envelope and use it as the playback slider."""

from array import array
import logging
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRectF, QRunnable, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QSlider

SAMPLE_RATE = 8000
BUCKET_SAMPLES = 320  # 40 ms


def read_peaks(path, cancelled):
    import av

    peaks = array("H")
    with av.open(str(path)) as container:
        stream = container.streams.audio[0]
        layout = stream.codec_context.layout
        channels = len(layout.channels)
        resampler = av.AudioResampler(format="s16", layout=layout, rate=SAMPLE_RATE)
        start = round(stream.start_time * stream.time_base * SAMPLE_RATE) if stream.start_time is not None else None
        cursor = 0

        def collect(frame):
            nonlocal start, cursor
            if frame.pts is not None and frame.time_base is not None:
                frame_start = round(frame.pts * frame.time_base * SAMPLE_RATE)
                if start is None:
                    start = frame_start - cursor
                # Trim codec priming and leave silence for gaps in media timestamps.
                position = frame_start - start
            else:
                position = cursor
            offset = max(0, cursor - position)
            samples = memoryview(frame.planes[0]).cast("h")
            while offset < frame.samples:
                bucket, used = divmod(position + offset, BUCKET_SAMPLES)
                count = min(frame.samples - offset, BUCKET_SAMPLES - used)
                if bucket >= len(peaks):
                    peaks.extend(array("H", [0]) * (bucket + 1 - len(peaks)))
                span = samples[offset * channels:(offset + count) * channels]
                peaks[bucket] = max(peaks[bucket], max(span), -min(span))
                offset += count
            cursor = max(cursor, position + frame.samples)

        for frame in container.decode(stream):
            if cancelled.is_set():
                return None
            for output in resampler.resample(frame):
                collect(output)
        for output in resampler.resample(None):
            collect(output)
        if stream.duration is not None:
            length = round(stream.duration * stream.time_base * SAMPLE_RATE)
            count = (length + BUCKET_SAMPLES - 1) // BUCKET_SAMPLES
            if count > len(peaks):
                peaks.extend(array("H", [0]) * (count - len(peaks)))
    return peaks


class _PeakSignals(QObject):
    ready = Signal(object, object)


class _PeakJob(QRunnable):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.cancelled = Event()
        self.signals = _PeakSignals()

    def run(self):
        try:
            peaks = None if self.cancelled.is_set() else read_peaks(self.path, self.cancelled)
        except Exception:
            # Qt can still play and seek when the envelope decoder cannot read a file.
            logging.getLogger(__name__).debug("Could not decode playback waveform", exc_info=True)
            peaks = None
        if not self.cancelled.is_set():
            self.signals.ready.emit(self.cancelled, peaks)


class WaveformSlider(QSlider):
    def __init__(self, pool, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.pool = pool
        self.source = None
        self.job = None
        self.peaks = None
        self.played = QColor("#F18239")
        self.remaining = QColor("#E6D4C7")
        self._bars = []
        self._bar_count = 0
        self.setAccessibleName("재생 위치")
        self.setRange(0, 0)
        self.setMinimumHeight(48)
        self.valueChanged.connect(self.update)
        self.sliderMoved.connect(self.update)
        self.rangeChanged.connect(self.update)

    def set_colors(self, played, remaining):
        self.played, self.remaining = QColor(played), QColor(remaining)
        self.update()

    def set_audio(self, url):
        source = Path(url.toLocalFile()) if url.isLocalFile() else None
        if source == self.source:
            return
        self.cancel_decode()
        self.source = source
        self.peaks = None
        self._bar_count = 0
        self.update()
        if source is not None:
            self.job = _PeakJob(source)
            self.job.signals.ready.connect(self._waveform_ready, Qt.ConnectionType.QueuedConnection)
            self.pool.start(self.job)

    def cancel_decode(self):
        if self.job is not None:
            self.job.cancelled.set()
            self.job = None

    def _waveform_ready(self, cancelled, peaks):
        if self.job is not None and cancelled is self.job.cancelled:
            self.job = None
            self.peaks = peaks
            self._bar_count = 0
            self.update()

    def _display_bars(self, count):
        if count != self._bar_count:
            highest = max(1, max(self.peaks))
            length = len(self.peaks)
            self._bars = [
                (max(self.peaks[index * length // count:max(index * length // count + 1,
                                                            (index + 1) * length // count)]) / highest) ** 0.6
                for index in range(count)
            ]
            self._bar_count = count
        return self._bars

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        width, center = max(1, self.width() - 8), self.height() / 2
        fraction = self.sliderPosition() / max(1, self.maximum())
        if self.peaks is None or not self.peaks:
            painter.setBrush(self.remaining)
            painter.drawRoundedRect(QRectF(4, center - 1, width, 2), 1, 1)
            if fraction:
                painter.setBrush(self.played)
                painter.drawRoundedRect(QRectF(4, center - 1, fraction * width, 2), 1, 1)
        else:
            count = min(len(self.peaks), max(1, width // 8))
            step = width / count
            bar_width = min(6, step * .68)
            for index, amp in enumerate(self._display_bars(count)):
                height = bar_width + amp * (self.height() - 8 - bar_width)
                x = 4 + (index + .5) * step
                painter.setBrush(self.played if index < fraction * count else self.remaining)
                painter.drawRoundedRect(QRectF(x - bar_width / 2, center - height / 2, bar_width, height),
                                        bar_width / 2, bar_width / 2)
        if self.hasFocus():
            pen = painter.pen()
            pen.setStyle(Qt.PenStyle.DotLine)
            pen.setColor(self.played)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect().adjusted(0, 0, -1, -1)), 5, 5)

    def _seek_at(self, event):
        fraction = (event.position().x() - 4) / max(1, self.width() - 8)
        self.setSliderPosition(round(self.maximum() * min(1, max(0, fraction))))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > 0:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.setSliderDown(True)
            self._seek_at(event)
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._seek_at(event)
            event.accept()
        else:
            event.ignore()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self._seek_at(event)
            self.setSliderDown(False)
            event.accept()
        else:
            event.ignore()
