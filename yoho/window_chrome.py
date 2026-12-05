"""Window controls and pointer gestures for the workbench's borderless frame."""
import sys

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QToolButton, QWidget

from .workbench_theme import icon


class WindowResizeGrip(QWidget):
    def __init__(self, window, edges, cursor):
        super().__init__(window)
        self.edges = edges
        self.setCursor(cursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.start = None

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        window = self.window()
        handle = window.windowHandle()
        if handle is None or not handle.startSystemResize(self.edges):
            self.start = event.globalPosition().toPoint(), window.geometry()
        event.accept()

    def mouseMoveEvent(self, event):
        if self.start is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return super().mouseMoveEvent(event)
        origin, rect = self.start
        delta = event.globalPosition().toPoint() - origin
        window = self.window()
        edge = Qt.Edge
        left = bool(self.edges & edge.LeftEdge)
        top = bool(self.edges & edge.TopEdge)
        width = rect.width()
        height = rect.height()
        if self.edges & (edge.LeftEdge | edge.RightEdge):
            width = max(window.minimumWidth(), min(window.maximumWidth(), width + (-delta.x() if left else delta.x())))
        if self.edges & (edge.TopEdge | edge.BottomEdge):
            height = max(window.minimumHeight(), min(window.maximumHeight(), height + (-delta.y() if top else delta.y())))
        x = rect.right() + 1 - width if left else rect.x()
        y = rect.bottom() + 1 - height if top else rect.y()
        window.setGeometry(x, y, width, height)
        event.accept()

    def mouseReleaseEvent(self, event):
        self.start = None
        super().mouseReleaseEvent(event)


class WindowChrome(QObject):
    def __init__(self, window, title_bar, tabs, layout):
        super().__init__(window)
        self.window, self.title_bar, self.tabs = window, title_bar, tabs
        self.drag = None
        self.fallback_offset = None
        self.colors = window.colors
        controls = QWidget(title_bar)
        buttons = QHBoxLayout(controls)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(3)
        self.minimize = self.add_button('windowMinimize', '최소화', window.showMinimized)
        self.maximize = self.add_button('windowMaximize', '최대화', self.toggle_maximize)
        self.close = self.add_button('windowClose', '창 닫기', window.close)
        for button in (self.close, self.minimize, self.maximize) if sys.platform == 'darwin' else (self.minimize, self.maximize, self.close):
            buttons.addWidget(button)
        if sys.platform == 'darwin':
            layout.insertWidget(0, controls)
        else:
            layout.addWidget(controls)

        e, c = Qt.Edge, Qt.CursorShape
        self.grips = [WindowResizeGrip(window, edges, cursor) for edges, cursor in (
            (e.LeftEdge, c.SizeHorCursor), (e.RightEdge, c.SizeHorCursor),
            (e.TopEdge, c.SizeVerCursor), (e.BottomEdge, c.SizeVerCursor),
            (e.TopEdge | e.LeftEdge, c.SizeFDiagCursor), (e.TopEdge | e.RightEdge, c.SizeBDiagCursor),
            (e.BottomEdge | e.LeftEdge, c.SizeBDiagCursor), (e.BottomEdge | e.RightEdge, c.SizeFDiagCursor),
        )]
        for widget in (window, title_bar, tabs):
            widget.installEventFilter(self)
        self.update_icons(self.colors)
        self.arrange_grips()

    def add_button(self, name, label, action):
        button = QToolButton()
        button.setObjectName(name)
        button.setProperty('windowControl', True)
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.setFixedSize(32, 29)
        button.setIconSize(QSize(15, 15))
        button.clicked.connect(action)
        return button

    def update_icons(self, colors):
        self.colors = colors
        self.minimize.setIcon(icon('window-minimize', colors))
        self.close.setIcon(icon('window-close', colors))
        self.update_maximize()

    def update_maximize(self):
        maximized = self.window.isMaximized()
        label = '이전 크기로 복원' if maximized else '최대화'
        self.maximize.setToolTip(label)
        self.maximize.setAccessibleName(label)
        self.maximize.setIcon(icon('window-restore' if maximized else 'window-maximize', self.colors))

    def toggle_maximize(self):
        if self.window.isMaximized():
            self.window.showNormal()
        else:
            self.window.showMaximized()

    def arrange_grips(self):
        width, height = self.window.width(), self.window.height()
        edge, corner = 5, 11
        enabled = not (self.window.isMaximized() or self.window.isFullScreen())
        for grip, rect in zip(self.grips, (
            QRect(0, corner, edge, height - corner * 2), QRect(width - edge, corner, edge, height - corner * 2),
            QRect(corner, 0, width - corner * 2, edge), QRect(corner, height - edge, width - corner * 2, edge),
            QRect(0, 0, corner, corner), QRect(width - corner, 0, corner, corner),
            QRect(0, height - corner, corner, corner), QRect(width - corner, height - corner, corner, corner),
        )):
            grip.setGeometry(rect)
            grip.setVisible(enabled)
            grip.raise_()

    def eventFilter(self, widget, event):
        kind = event.type()
        if widget is self.window:
            if kind in (QEvent.Type.Resize, QEvent.Type.WindowStateChange):
                self.arrange_grips()
            if kind == QEvent.Type.WindowStateChange:
                self.update_maximize()
            return False

        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if event.button() != Qt.MouseButton.LeftButton or (
                    widget is self.tabs and self.tabs.tabAt(event.position().toPoint()) >= 0):
                return False
            if kind == QEvent.Type.MouseButtonDblClick:
                self.drag = None
                self.toggle_maximize()
            else:
                self.drag = event.globalPosition().toPoint()
            return True
        if kind == QEvent.Type.MouseButtonRelease and (self.drag is not None or self.fallback_offset is not None):
            self.drag = self.fallback_offset = None
            return True
        if kind == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton:
            cursor = event.globalPosition().toPoint()
            if self.fallback_offset is not None:
                self.window.move(cursor - self.fallback_offset)
                return True
            if self.drag is not None and (cursor - self.drag).manhattanLength() >= QApplication.startDragDistance():
                origin, self.drag = self.drag, None
                handle = self.window.windowHandle()
                if handle is None or not handle.startSystemMove():
                    offset = origin - self.window.pos()
                    if self.window.isMaximized():
                        fraction = offset.x() / self.window.width()
                        self.window.showNormal()
                        offset = QPoint(round(fraction * self.window.width()), offset.y())
                    self.fallback_offset = offset
                    self.window.move(cursor - offset)
                return True
        return False
