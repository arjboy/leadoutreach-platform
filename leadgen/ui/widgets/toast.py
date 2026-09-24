"""Non-blocking toasts stacked bottom-right of a host widget; auto-dismiss."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPropertyAnimation, QTimer, Qt
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QWidget

from .. import icons, theme
from .base import apply_shadow, button, label

KIND_ICON = {"info": ("info", "info"), "success": ("check-circle", "success"), "warning": ("alert", "warning"),
             "danger": ("x-circle", "danger")}


class Toast(QWidget):
    def __init__(self, host: QWidget, message: str, kind: str = "info",
                 action: tuple[str, Callable[[], None]] | None = None, timeout: int = 3500) -> None:
        super().__init__(host)
        self.kind = kind
        self.message = message
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 18)  # room for the shadow
        self.frame = QFrame()
        self.frame.setObjectName("Overlay")
        apply_shadow(self.frame, "md")
        outer.addWidget(self.frame)
        lay = QHBoxLayout(self.frame)
        lay.setContentsMargins(14, 10, 8, 10)
        lay.setSpacing(10)
        ic_name, role = KIND_ICON.get(kind, KIND_ICON["info"])
        ic = QLabel()
        ic.setPixmap(icons.pixmap(ic_name, role, 16))
        ic.setFixedSize(16, 16)
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop if len(message) > 60 else Qt.AlignmentFlag.AlignVCenter)
        self.text = label(message, None, wrap=True)
        self.text.setMaximumWidth(320)
        lay.addWidget(self.text, 1)
        if action:
            b = button(action[0], variant="ghost", size="sm")
            b.setStyleSheet(f"color: {theme.hex_('accent_text')}; font-weight: 600;")
            b.clicked.connect(lambda: (action[1](), self.dismiss()))
            lay.addWidget(b)
        close = button("", "x", "ghost", "sm", icon_role="text_faint")
        close.clicked.connect(self.dismiss)
        lay.addWidget(close)
        self._fx = QGraphicsOpacityEffect(self)
        self._fx.setOpacity(0.0)
        self.setGraphicsEffect(self._fx)
        self._anim = QPropertyAnimation(self._fx, b"opacity", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._closing = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        if timeout > 0:
            self._timer.start(timeout)
        self.adjustSize()

    def enterEvent(self, _e) -> None:  # noqa: N802
        self._timer.stop()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        if not self._closing:
            self._timer.start(1800)

    def appear(self) -> None:
        self.show()
        self.raise_()
        self._anim.stop()
        self._anim.setStartValue(self._fx.opacity())
        self._anim.setEndValue(1.0)
        self._anim.start()

    def dismiss(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._anim.stop()
        self._anim.setStartValue(self._fx.opacity())
        self._anim.setEndValue(0.0)
        self._anim.finished.connect(self._gone)
        self._anim.start()

    def _gone(self) -> None:
        self.hide()
        host = self.parentWidget()
        if host is not None:
            ToastManager.for_host(host)._drop(self)
        self.deleteLater()


class ToastManager(QObject):
    _by_host: dict[int, "ToastManager"] = {}
    MAX = 4

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.host = host
        self.toasts: list[Toast] = []
        self.history: list[tuple[str, str]] = []  # (kind, message) for tests/diagnostics
        host.installEventFilter(self)
        ToastManager._by_host[id(host)] = self

    @classmethod
    def for_host(cls, host: QWidget) -> "ToastManager":
        return cls._by_host.get(id(host)) or cls(host)

    def show_toast(self, message: str, kind: str = "info", action=None, timeout: int = 3500) -> Toast:
        self.history.append((kind, message))
        t = Toast(self.host, message, kind, action, timeout)
        self.toasts.append(t)
        while len(self.toasts) > self.MAX:
            self.toasts[0].dismiss()
            self.toasts.pop(0)
        self._layout()
        t.appear()
        return t

    def _drop(self, t: Toast) -> None:
        if t in self.toasts:
            self.toasts.remove(t)
        self._layout()

    def _layout(self) -> None:
        y = self.host.height() - 8
        for t in reversed(self.toasts):
            t.adjustSize()
            y -= t.height() - 6
            t.move(self.host.width() - t.width() - 8, y)
            t.raise_()

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.host and ev.type() == QEvent.Type.Resize:
            self._layout()
        return False
