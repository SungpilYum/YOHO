from array import array
from threading import Event
import wave

from PySide6.QtCore import QPoint, QThreadPool, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from yoho.waveform import read_peaks, WaveformSlider
from yoho.workspace_check import wait


def make_audio(path, levels):
    with wave.open(str(path), "wb") as output:
        output.setparams((2, 2, 16000, 0, "NONE", "not compressed"))
        for level in levels:
            # Opposite stereo phases should retain the actual peak, including silence.
            output.writeframes((array("h", [level, -level]) * 16000).tobytes())


def test_waveform_uses_recorded_amplitude_and_keeps_silence(tmp_path):
    path = tmp_path / "녹음.wav"
    make_audio(path, [0, 2000, 10000, 0])
    stop = Event()
    peaks = read_peaks(path, stop)
    assert len(peaks) == 100
    assert max(peaks[:23]) == max(peaks[77:]) == 0
    assert 1500 < max(peaks[27:48]) < 3500
    assert 8500 < max(peaks[52:73]) < 11500
    stop.set()
    assert read_peaks(path, stop) is None


def test_waveform_tracks_latest_file_and_supports_drag_and_keyboard(tmp_path):
    app = QApplication.instance() or QApplication([])
    first, second = tmp_path / "first.wav", tmp_path / "second.wav"
    make_audio(first, [2000, 0, 0])
    make_audio(second, [0, 12000, 0, 0])
    pool = QThreadPool()
    slider = WaveformSlider(pool)
    moved, actions = [], []
    slider.sliderMoved.connect(moved.append)
    slider.actionTriggered.connect(actions.append)
    slider.resize(400, 52)
    slider.setRange(0, 4000)
    slider.show()
    try:
        slider.set_audio(QUrl.fromLocalFile(str(first)))
        slider.set_audio(QUrl.fromLocalFile(str(second)))
        wait(app, lambda: slider.peaks is not None)
        assert max(slider.peaks[26:49]) >= 11000 and max(slider.peaks[:23]) == 0
        assert not slider.grab().isNull()
        QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=QPoint(102, 26))
        QTest.mouseMove(slider, QPoint(298, 26))
        QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=QPoint(298, 26))
        assert moved[0] == 1000 and moved[-1] == 3000 and not slider.isSliderDown()
        QTest.keyClick(slider, Qt.Key.Key_Right)
        assert actions and slider.value() == 3001
        slider.set_audio(QUrl())
        assert slider.peaks is None
    finally:
        slider.close()
        pool.waitForDone()
