"""Collapsible left navigation."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ... import branding
from .. import icons, theme
from .base import button, label, set_prop

EXPANDED_W = 228
COLLAPSED_W = 64


class LogoMark(QWidget):
    def __init__(self, size: int = 28, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        theme.on_change(lambda *_: self.update(), self)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 8, 8)
        p.fillPath(path, theme.c("accent"))
        s = int(self.width() * 0.62)
        p.drawPixmap((self.width() - s) // 2, (self.height() - s) // 2 + 1,
                     icons.pixmap("map-pin", "on_accent", s, stroke=2.4))
        p.end()


class NavButton(QPushButton):
    def __init__(self, key: str, title: str, icon: str, enabled: bool = True, hint: str = "") -> None:
        super().__init__(title)
        self.key, self.title_text, self.icon_name, self.hint = key, title, icon, hint
        self.setProperty("nav", True)
        self.setProperty("active", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)
        self.setEnabled(enabled)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(34)
        self._collapsed = False
        self._refresh_icon()
        theme.on_change(lambda *_: self._refresh_icon(), self)
        if not enabled:
            self.setToolTip(f"{title} is coming in a later update")

    def _refresh_icon(self) -> None:
        active = bool(self.property("active"))
        self.setIcon(icons.icon(self.icon_name, "text" if active else "text_muted", 16, active_color="text"))
        self.setIconSize(QSize(16, 16))

    def set_active(self, on: bool) -> None:
        set_prop(self, "active", on)
        self._refresh_icon()

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self.setText("" if collapsed else self.title_text)
        self.setToolTip(self.title_text if collapsed else ("" if self.isEnabled() else self.toolTip()))
        self.setStyleSheet("padding-left: 14px;" if collapsed else "padding-left: 10px;")

    def paintEvent(self, e) -> None:  # noqa: N802
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.property("active"):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.c("accent"))
            p.drawRoundedRect(QRectF(0, 9, 3, self.height() - 18), 1.5, 1.5)
        if not self._collapsed and (not self.isEnabled() or self.hint):
            f = theme.font("caption")
            p.setFont(f)
            txt = "Soon" if not self.isEnabled() else self.hint
            w = QFontMetrics(f).horizontalAdvance(txt) + 12
            r = QRectF(self.width() - w - 8, (self.height() - 18) / 2, w, 18)
            if not self.isEnabled():
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.c("neutral_soft"))
                p.drawRoundedRect(r, 9, 9)
            p.setPen(theme.c("text_faint"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, txt)
        p.end()


class Sidebar(QWidget):
    navigate = Signal(str)
    collapsedChanged = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(EXPANDED_W)
        self._collapsed = False
        self._buttons: dict[str, NavButton] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 14, 12, 12)
        lay.setSpacing(2)
        brand = QHBoxLayout()
        brand.setContentsMargins(4, 0, 0, 0)
        brand.setSpacing(10)
        self.logo = LogoMark()
        brand.addWidget(self.logo)
        self.wordmark = label(branding.APP_NAME, "h3")
        self.wordmark.setStyleSheet("font-size: 15px; font-weight: 700;")
        brand.addWidget(self.wordmark, 1)
        self.collapse_btn = button("", "panel-left", "ghost", "sm", tooltip="Collapse sidebar")
        self.collapse_btn.clicked.connect(self.toggle)
        brand.addWidget(self.collapse_btn)
        lay.addLayout(brand)
        lay.addSpacing(18)
        self._nav = QVBoxLayout()
        self._nav.setSpacing(2)
        lay.addLayout(self._nav)
        lay.addStretch(1)
        self._bottom = QVBoxLayout()
        self._bottom.setSpacing(2)
        lay.addLayout(self._bottom)
        self._anim = QPropertyAnimation(self, b"minimumWidth", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim2 = QPropertyAnimation(self, b"maximumWidth", self)
        self._anim2.setDuration(180)
        self._anim2.setEasingCurve(QEasingCurve.Type.OutCubic)

    def add_item(self, key: str, title: str, icon: str, enabled: bool = True, bottom: bool = False,
                 hint: str = "") -> NavButton:
        b = NavButton(key, title, icon, enabled, hint)
        b.clicked.connect(lambda: self.navigate.emit(key))
        (self._bottom if bottom else self._nav).addWidget(b)
        self._buttons[key] = b
        b.set_collapsed(self._collapsed)
        return b

    def clear_items(self) -> None:
        for b in self._buttons.values():
            b.setParent(None)
            b.deleteLater()
        self._buttons.clear()

    def buttons(self) -> dict[str, NavButton]:
        return dict(self._buttons)

    def set_active(self, key: str) -> None:
        for k, b in self._buttons.items():
            b.set_active(k == key)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def toggle(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool, animate: bool = True) -> None:
        self._collapsed = collapsed
        target = COLLAPSED_W if collapsed else EXPANDED_W
        self.wordmark.setVisible(not collapsed)
        self.logo.setVisible(not collapsed)
        self.collapse_btn.setToolTip("Expand sidebar" if collapsed else "Collapse sidebar")
        for b in self._buttons.values():
            b.set_collapsed(collapsed)
        if animate and self.isVisible():
            for a in (self._anim, self._anim2):
                a.stop()
                a.setStartValue(self.width())
                a.setEndValue(target)
                a.start()
        else:
            self.setFixedWidth(target)
        self.collapsedChanged.emit(collapsed)
