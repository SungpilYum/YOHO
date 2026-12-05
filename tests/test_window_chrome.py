from queue import Queue
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from yoho.preferences import Preferences
from yoho.startup import StartupDialog
from yoho.whisper_backend import WPE_PRESET
from yoho.workbench import Workbench
from yoho.workspace_check import wait


@pytest.mark.parametrize('theme', ('light', 'dark'))
def test_launch_artwork_is_borderless(theme):
    app = QApplication.instance() or QApplication([])
    messages = Queue()
    service = SimpleNamespace(events=messages, send=lambda *_: None, close=lambda **_: None,
                              process=SimpleNamespace(is_alive=lambda: True))
    splash = StartupDialog(service, 'moss', theme=theme)
    splash.show()
    try:
        assert splash.windowFlags() & Qt.WindowType.FramelessWindowHint
        assert not splash.logo.pixmap().isNull()
        assert splash.bar.maximum() == 0
        assert splash.detail.isVisible() and splash.detail.text() == 'AI가 받아 적을 준비 중…'
        assert splash.stage_label.isHidden() and splash.exit_button.isHidden()
        messages.put(('stage', (60, '모델을 읽는 중', 'cpu')))
        wait(app, lambda: splash.bar.value() == 60)
        messages.put(('ready', {'device': 'cpu'}))
        wait(app, lambda: not splash.isVisible())
        assert splash.result() == QDialog.DialogCode.Accepted
        assert splash.bar.value() == 100
    finally:
        splash.reject()
        splash.worker.wait(2000)


@pytest.mark.parametrize(('engine', 'model'), [('moss', 'MOSS'), (WPE_PRESET, 'WPE · Whisper Turbo')])
def test_model_switch_uses_launch_artwork_and_keeps_model_context(engine, model):
    app = QApplication.instance() or QApplication([])
    messages = Queue()
    service = SimpleNamespace(events=messages, send=lambda *_: None, close=lambda **_: None,
                              process=SimpleNamespace(is_alive=lambda: True))
    parent = QDialog()
    switching = StartupDialog(service, engine, theme='dark', parent=parent)
    switching.show()
    try:
        assert switching.windowFlags() & Qt.WindowType.FramelessWindowHint
        assert switching.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        assert switching.parentWidget() is parent and switching.bar.maximum() == 0
        assert switching.detail.text() == '잠깐만요, AI가 새 모델을 깨우고 있어요.'
        assert switching.exit_button.isVisible() and switching.exit_button.text() == '취소'
        assert switching.target_label.isVisible() and switching.target_label.text() == f'{model} 불러오는 중'
        messages.put(('stage', (60, '모델을 읽는 중', 'cpu')))
        wait(app, lambda: switching.bar.value() == 60)
        assert switching.target_label.text() == f'{model} 불러오는 중 · CPU'
        assert switching.detail.text() == '잠깐만요, AI가 새 모델을 깨우고 있어요.'

        messages.put(('error', '모델 파일을 열지 못했습니다.'))
        wait(app, lambda: switching.stage_label.text() == '모델 파일을 열지 못했습니다.')
        assert switching.stage_label.isVisible() and switching.target_label.isHidden()
        assert switching.exit_button.text() == '닫기'
    finally:
        switching.reject()
        switching.worker.wait(2000)


def test_borderless_title_bar_maximizes_restores_and_keeps_tab_clicks(tmp_path):
    app = QApplication.instance() or QApplication([])
    shell = Workbench(workspace_root=tmp_path, preferences=Preferences(), preview=True)
    shell.show()
    app.processEvents()
    chrome = shell.window_chrome
    try:
        assert shell.windowFlags() & Qt.WindowType.FramelessWindowHint
        assert all(grip.isVisible() for grip in chrome.grips)
        assert len({grip.edges for grip in chrome.grips}) == 8
        QTest.mouseDClick(shell.tabs, Qt.MouseButton.LeftButton, pos=QPoint(30, 12))
        wait(app, shell.isMaximized)
        assert all(grip.isHidden() for grip in chrome.grips)
        assert chrome.maximize.accessibleName() == '이전 크기로 복원'
        chrome.maximize.click()
        wait(app, lambda: not shell.isMaximized())
        shell.tabs.addTab('축어록')
        QTest.mouseDClick(shell.tabs, Qt.MouseButton.LeftButton, pos=shell.tabs.tabRect(0).center())
        assert not shell.isMaximized()
        chrome.minimize.click()
        wait(app, shell.isMinimized)
        shell.showNormal()
        chrome.close.click()
        assert not shell.isVisible()
    finally:
        shell.close()


def test_borderless_drag_and_resize_when_platform_has_no_system_gestures(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    shell = Workbench(workspace_root=tmp_path, preferences=Preferences(), preview=True)
    shell.show()
    app.processEvents()
    handle = shell.windowHandle()
    monkeypatch.setattr(type(handle), 'startSystemMove', lambda *_: False)
    monkeypatch.setattr(type(handle), 'startSystemResize', lambda *_: False)

    def drag(widget, local, delta):
        start = widget.mapToGlobal(local)
        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        for kind, offset, button, buttons in (
            (QEvent.Type.MouseButtonPress, QPoint(), left, left),
            (QEvent.Type.MouseMove, delta, none, left),
            (QEvent.Type.MouseButtonRelease, delta, left, none),
        ):
            QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(local + offset), QPointF(start + offset),
                                                       button, buttons, Qt.KeyboardModifier.NoModifier))

    try:
        original = shell.geometry()
        drag(shell.tabs, QPoint(30, 12), QPoint(50, 38))
        assert shell.geometry().topLeft() == original.topLeft() + QPoint(50, 38)
        corner = shell.window_chrome.grips[-1]
        drag(corner, corner.rect().center(), QPoint(60, 42))
        assert shell.width() == original.width() + 60
        assert shell.height() == original.height() + 42
    finally:
        shell.close()
