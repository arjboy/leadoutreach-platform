"""Collapsible left navigation."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPixmap
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ... import branding
from .. import icons, theme
from .base import button, label, set_prop

EXPANDED_W = 228
COLLAPSED_W = 64


class LogoMark(QWidget):
    """The app icon (leadgen/resources/brand/icon.png), scaled crisply."""
    def __init__(self, size: int = 28, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._pm = QPixmap(branding.brand_file("icon.png"))

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        dpr = self.devicePixelRatioF()
        pm = self._pm.scaled(int(self.width() * dpr), int(self.height() * dpr), Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        p.drawPixmap(0, 0, pm)
        p.end()


class Wordmark(QWidget):
    """The LeadOutreach logo with its name; the dark-text or white-text file follows the theme."""
    def __init__(self, height: int = 24, parent=None) -> None:
        super().__init__(parent)
        self._pms = {"dark": QPixmap(branding.brand_file("logo-for-dark-ui.png")),
                     "light": QPixmap(branding.brand_file("logo-for-light-ui.png"))}
        self._h = height
        ref = self._pms["dark"]
        self.setFixedSize(round(height * ref.width() / max(1, ref.height())), height)
        self.setAccessibleName(branding.APP_NAME)
        theme.on_change(lambda *_: self.update(), self)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        src = self._pms["dark" if theme.current_name() == "dark" else "light"]
        dpr = self.devicePixelRatioF()
        pm = src.scaled(int(self.width() * dpr), int(self.height() * dpr), Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        p.drawPixmap(0, (self.height() - round(pm.height() / dpr)) // 2, pm)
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
        brand = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._brand = brand
        brand.setContentsMargins(4, 0, 0, 0)
        brand.setSpacing(10)
        self.logo = LogoMark(28)                   # collapsed: icon only
        self.logo.hide()
        brand.addWidget(self.logo, 0, Qt.AlignmentFlag.AlignHCenter)
        self.wordmark = Wordmark(24)               # expanded: the logo with its name, matching the theme
        brand.addWidget(self.wordmark)
        brand.addStretch(1)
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
        self.logo.setVisible(collapsed)
        self._brand.setDirection(QBoxLayout.Direction.TopToBottom if collapsed else QBoxLayout.Direction.LeftToRight)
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
