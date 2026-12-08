"""Keyboard-first audio preview and time selection for inserting and splitting rows."""
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, QUrl, Signal, QSignalBlocker
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QDoubleSpinBox, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QVBoxLayout, QWidget)

from .domain import timestamp
from .workbench_theme import PALETTES


class RangeTimeline(QWidget):
    changed = Signal(int, int)
    activated = Signal(int)
    margin = 15
    track_y = 45

    def __init__(self, lower, upper, split, theme, parent=None):
        super().__init__(parent)
        self.lower, self.upper, self.split = lower, upper, split
        self.handles = [(lower + upper) // 2] if split else [lower, upper]
        self.active = 0
        self.playhead = lower
        self.stamps = []
        self.drag_offset = None
        self.colors = PALETTES[theme]
        self.setAccessibleName('분할 시각 막대' if split else '시작과 종료 범위 막대')
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(66)
        self.setMaximumHeight(72)

    def handle_bounds(self, index):
        if self.split:
            return self.lower + 1, self.upper - 1
        gap = int(self.upper > self.lower)
        if index == 0:
            return self.lower, self.handles[1] - gap
        return self.handles[0] + gap, self.upper

    def set_handle(self, index, position):
        low, high = self.handle_bounds(index)
        position = max(low, min(high, position))
        if position != self.handles[index]:
            self.handles[index] = position
            self.changed.emit(index, position)
            self.update()

    def set_active(self, index):
        self.active = index
        self.update()

    def set_playhead(self, position):
        self.playhead = max(self.lower, min(self.upper, position))
        self.update()

    def add_stamp(self, position):
        position = max(self.lower, min(self.upper, position))
        self.stamps = [value for value in self.stamps if value != position][-1:] + [position]
        self.update()

    def x_at(self, position):
        width = max(1, self.width() - 2 * self.margin)
        return self.margin + (position - self.lower) * width / max(1, self.upper - self.lower)

    def time_at(self, x):
        width = max(1, self.width() - 2 * self.margin)
        return self.lower + round((x - self.margin) * (self.upper - self.lower) / width)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        x = event.position().x()
        distances = [abs(x - self.x_at(value)) for value in self.handles]
        if len(distances) == 2 and abs(distances[0] - distances[1]) < 1:
            first = self.x_at(self.handles[0])
            index = 0 if x < first else 1
        else:
            index = min(range(len(distances)), key=distances.__getitem__)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.activated.emit(index)
        self.drag_offset = x - self.x_at(self.handles[index]) if distances[index] <= 9 else 0
        self.set_handle(index, self.time_at(x - self.drag_offset))
        event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is None:
            return super().mouseMoveEvent(event)
        self.set_handle(self.active, self.time_at(event.position().x() - self.drag_offset))
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.drag_offset is None:
            return super().mouseReleaseEvent(event)
        self.set_handle(self.active, self.time_at(event.position().x() - self.drag_offset))
        self.drag_offset = None
        event.accept()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = self.track_y
        accent = QColor(self.colors['accent'])
        handle_color = QColor(self.colors['text'])
        track = QColor(self.colors['track'])
        stamp_color = QColor(self.colors['speakers'])

        def line(color, width, a, b):
            painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(*a), QPointF(*b))

        low = self.x_at(self.lower)
        high = self.x_at(self.upper)
        line(track, 6, (low, y), (high, y))
        left, right = (low, high) if self.split else (self.x_at(self.handles[0]), self.x_at(self.handles[1]))
        fill = QColor(accent)
        fill.setAlpha(105)
        line(fill, 6, (left, y), (right, y))
        head = self.x_at(self.playhead)
        if head > left:
            line(accent, 3, (left, y), (min(head, right), y))
        line(accent, 2, (head, y - 9), (head, y + 13))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawPolygon(QPolygonF([QPointF(head - 4, y + 13), QPointF(head + 4, y + 13),
                                      QPointF(head, y + 8)]))

        for n, marker in enumerate(self.handles):
            x = self.x_at(marker)
            color = accent if n == self.active else handle_color
            side = 1 if n == 0 else -1
            line(color, 2, (x, y - 7), (x, y + 7))
            line(color, 2, (x, y - 7), (x + side * 5, y - 7))
            line(color, 2, (x, y + 7), (x + side * 5, y + 7))
            if n == self.active and self.hasFocus():
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(self.colors['focus']), 1, Qt.PenStyle.DotLine))
                painter.drawRoundedRect(QRectF(x - 8, y - 11, 16, 22), 4, 4)

        for index, position in enumerate(self.stamps):
            x = self.x_at(position)
            line(stamp_color, 2, (x, y - 16), (x, y + 5))
            label_offset = 13 if index and abs(x - self.x_at(self.stamps[0])) < 14 else 0
            painter.setPen(stamp_color)
            painter.drawText(QRectF(x - 7, y - 31 - label_offset, 14, 14), Qt.AlignmentFlag.AlignCenter, str(index + 1))


class RowTimeDialog(QDialog):
    def __init__(self, parent, audio, bounds, *, split=False):
        super().__init__(parent)
        self.split = split
        self.setWindowTitle('행 분할 시간' if split else '새 행의 시작과 종료 시간')
        self.setMinimumWidth(455)
        self.lower, self.upper = (round(seconds * 1000) for seconds in bounds)
        self.active = 0
        self.preview_position = None
        self.pending_playback = None
        self.playing = False
        self.result_times = None
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.player.setAudioOutput(self.output)
        self.has_audio = bool(audio and Path(audio).is_file())
        self.poll = QTimer(self, interval=18, timerType=Qt.TimerType.PreciseTimer)
        self.poll.timeout.connect(lambda: self.position_changed(self.player.position()))
        self.player.positionChanged.connect(self.position_changed)
        self.player.playbackStateChanged.connect(self.playback_changed)
        self.player.mediaStatusChanged.connect(self.media_status_changed)
        self.player.seekableChanged.connect(self.seekable_changed)

        layout = QVBoxLayout(self)
        self.steps = QLabel('←/→ 0.1초 · Ctrl 0.01초 · Shift 1초\nSpace 재생·일시정지 · T 스탬프 (최근 2개)')
        self.steps.setWordWrap(True)
        layout.addWidget(self.steps)
        preferences = getattr(parent, 'preferences', None)
        self.timeline = RangeTimeline(self.lower, self.upper, split, getattr(preferences, 'theme', 'light'), self)
        self.timeline.activated.connect(self.select_marker)
        layout.addWidget(self.timeline)
        range_labels = QHBoxLayout()
        range_labels.addWidget(QLabel(timestamp(bounds[0])))
        range_labels.addStretch()
        range_labels.addWidget(QLabel(timestamp(bounds[1])))
        layout.addLayout(range_labels)
        self.stamp_label = QLabel('찍은 시각 · —')
        self.stamp_label.setAccessibleName('찍은 재생 시각')
        layout.addWidget(self.stamp_label)

        grid = QGridLayout()
        self.numbers = []
        labels = ('분할 시각',) if split else ('시작 시간', '종료 시간')
        for index, text in enumerate(labels):
            number = QDoubleSpinBox()
            number.setDecimals(3)
            number.setSingleStep(.1)
            number.setSuffix(' 초')
            number.setKeyboardTracking(False)
            description = QLabel(text)
            description.setBuddy(number)
            number.setAccessibleName(text + ' 숫자 입력')
            number.valueChanged.connect(lambda value, i=index: self.timeline.set_handle(i, round(value * 1000)))
            grid.addWidget(description, 0, index * 2)
            grid.addWidget(number, 0, index * 2 + 1)
            self.numbers.append(number)
        self.sync_numbers()
        self.timeline.changed.connect(self.marker_changed)
        layout.addLayout(grid)

        self.play_button = QPushButton('재생')
        self.play_button.setEnabled(self.has_audio)
        self.play_button.clicked.connect(self.toggle_play)
        layout.addWidget(self.play_button)
        self.current_label = QLabel('오디오 연결 필요' if not self.has_audio else '재생 위치 · ' + timestamp(bounds[0]))
        layout.addWidget(self.current_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for target in (self, self.timeline, self.play_button, *self.numbers, *(n.lineEdit() for n in self.numbers)):
            target.installEventFilter(self)
        self.finished.connect(self.finish_playback)
        self.timeline.setFocus()
        if self.has_audio:
            self.player.setSource(QUrl.fromLocalFile(str(audio)))

    def sync_numbers(self):
        for index, number in enumerate(self.numbers):
            with QSignalBlocker(number):
                low, high = self.timeline.handle_bounds(index)
                number.setRange(low / 1000, high / 1000)
                number.setValue(self.timeline.handles[index] / 1000)

    def select_marker(self, index):
        self.active = index
        self.timeline.set_active(index)

    def playback_range(self):
        return (self.lower, self.upper) if self.split else tuple(self.timeline.handles)

    def marker_changed(self, index, value):
        self.sync_numbers()
        start, end = self.playback_range()
        if not self.playing:
            self.preview_position = None
            self.show_position(start)
        elif self.player.position() >= end:
            self.stop_at_end(end)
        elif self.player.position() < start:
            self.player.setPosition(start)
            self.show_position(start)

    def eventFilter(self, watched, event):
        for index, number in enumerate(self.numbers):
            if event.type() == QEvent.Type.FocusIn and watched in (number, number.lineEdit()):
                self.select_marker(index)
        if event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            key, modifiers = event.key(), event.modifiers()
            steps = {Qt.KeyboardModifier.NoModifier: 100, Qt.KeyboardModifier.ControlModifier: 10,
                     Qt.KeyboardModifier.ShiftModifier: 1000}
            direction = key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and modifiers in steps
            if direction and watched is self.numbers[self.active].lineEdit():
                return False
            plain = modifiers in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)
            confirm = plain and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            play = plain and key == Qt.Key.Key_Space
            stamp = plain and key == Qt.Key.Key_T
            if direction or confirm or play or stamp:
                event.accept()
                if event.type() == QEvent.Type.ShortcutOverride:
                    return True
                if direction:
                    marker = self.timeline.handles[self.active]
                    delta = steps[modifiers] * (-1 if key == Qt.Key.Key_Left else 1)
                    self.timeline.set_handle(self.active, marker + delta)
                elif confirm and not event.isAutoRepeat():
                    self.numbers[self.active].interpretText()
                    if not self.split and self.active == 0:
                        self.select_marker(1)
                        self.timeline.setFocus()
                    else:
                        self.accept()
                elif play and not event.isAutoRepeat():
                    self.toggle_play()
                elif stamp and self.playing and not event.isAutoRepeat():
                    self.timeline.add_stamp(self.player.position())
                    self.stamp_label.setText('찍은 시각 · ' + '   ·   '.join(
                        f'{index} {timestamp(value / 1000)}' for index, value in enumerate(self.timeline.stamps, 1)))
                return True
        return super().eventFilter(watched, event)

    def playback_changed(self, state):
        self.playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_button.setText('일시정지' if self.playing else '재생')
        if self.playing:
            self.poll.start()
        else:
            self.poll.stop()

    def media_status_changed(self, state):
        if state == QMediaPlayer.MediaStatus.InvalidMedia:
            self.pending_playback = None
            self.play_button.setEnabled(False)
            self.current_label.setText('오디오를 재생할 수 없습니다. 시간을 직접 입력할 수 있습니다.')

    def seekable_changed(self, seekable):
        if seekable and self.pending_playback is not None:
            self.pending_playback = None
            self.toggle_play()

    def show_position(self, position):
        self.timeline.set_playhead(position)
        if self.play_button.isEnabled():
            self.current_label.setText('재생 위치 · ' + timestamp(position / 1000))

    def position_changed(self, position):
        start, end = self.playback_range()
        if self.playing and position >= end:
            self.stop_at_end(end)
            return
        if start <= position < end:
            self.preview_position = position
        self.show_position(max(start, min(end, position)))

    def stop_at_end(self, end):
        self.player.pause()
        self.player.setPosition(end)
        self.preview_position = None
        self.show_position(end)

    def toggle_play(self):
        start, end = self.playback_range()
        if not self.play_button.isEnabled() or start == end:
            return
        if self.pending_playback is not None:
            self.pending_playback = None
            return
        if self.playing:
            self.player.pause()
            return
        if not self.player.isSeekable():
            self.pending_playback = start
            return
        if self.preview_position is None or not start <= self.preview_position < end:
            self.player.setPosition(start)
            self.show_position(start)
        self.player.play()

    def finish_playback(self, _result):
        self.pending_playback = None
        self.poll.stop()
        self.player.stop()

    def accept(self):
        for box in self.numbers:
            box.interpretText()
        self.result_times = tuple(value / 1000 for value in self.timeline.handles)
        super().accept()
