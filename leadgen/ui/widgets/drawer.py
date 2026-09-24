"""Right-side slide-in panel over a host widget."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from .. import theme
from .base import apply_shadow, button, label


class Drawer(QWidget):
    closed = Signal()

    def __init__(self, host: QWidget, width: int = 460) -> None:
        super().__init__(host)
        self.host = host
        self._w = width
        self._content: QWidget | None = None
        self.panel = QFrame(self)
        self.panel.setObjectName("Drawer")
        apply_shadow(self.panel, "lg")
        pl = QVBoxLayout(self.panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(20, 14, 12, 10)
        self.title = label("", "caption")
        head.addWidget(self.title, 1)
        self.close_btn = button("", "x", "ghost", "sm", tooltip="Close (Esc)")
        self.close_btn.clicked.connect(self.close_drawer)
        head.addWidget(self.close_btn)
        pl.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        pl.addLayout(self.body, 1)
        self._anim = QPropertyAnimation(self.panel, b"pos", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._closing = False
        self._anim.finished.connect(self._after_anim)
        host.installEventFilter(self)
        self.hide()

    def is_open(self) -> bool:
        return self.isVisible() and not self._closing

    def open(self, content: QWidget, title: str = "", animate: bool = True) -> None:
        if self._content is not None and self._content is not content:
            self.body.removeWidget(self._content)
            self._content.deleteLater()
        self._content = content
        self.body.addWidget(content)
        self.title.setText(title)
        self._closing = False
        self.setGeometry(self.host.rect())
        w = min(self._w, max(320, self.host.width() - 80))
        self.panel.resize(w, self.host.height())
        end = QPoint(self.host.width() - w, 0)
        self.show()
        self.raise_()
        if animate:
            self._anim.stop()
            self._anim.setStartValue(QPoint(self.host.width(), 0) if not self.panel.isVisible() or
                                     self.panel.x() >= self.host.width() else self.panel.pos())
            self._anim.setEndValue(end)
            self._anim.start()
        else:
            self.panel.move(end)
        self.setFocus()

    def content(self) -> QWidget | None:
        return self._content

    def close_drawer(self) -> None:
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._anim.stop()
        self._anim.setStartValue(self.panel.pos())
        self._anim.setEndValue(QPoint(self.host.width(), 0))
        self._anim.start()

    def _after_anim(self) -> None:
        if self._closing:
            self.hide()
            self._closing = False
            self.closed.emit()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if not self.panel.geometry().contains(e.position().toPoint()):
            self.close_drawer()

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Escape:
            self.close_drawer()
        else:
            super().keyPressEvent(e)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.host and ev.type() == QEvent.Type.Resize and self.isVisible():
            self.setGeometry(self.host.rect())
            w = self.panel.width()
            self.panel.resize(w, self.host.height())
            if not self._anim.state() == QPropertyAnimation.State.Running:
                self.panel.move(self.host.width() - w, 0)
        return False

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        base = theme.c("scrim")
        col = theme.c("scrim", base.alphaF() * 0.6)
        p.fillRect(self.rect(), col)
        p.end()
