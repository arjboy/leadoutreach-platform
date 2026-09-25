"""Opt-in 'Keep running in system tray' + desktop notifications for problems.

Off by default. When the user turns it on, closing the window hides LeadOutreach to the tray so schedules keep running;
"Quit" in the tray menu really exits. When it is off, a problem notification still pops up (a tray icon appears only for
that message and disappears again).
"""
from __future__ import annotations

import logging
from typing import Callable

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .. import branding
from . import icons

log = logging.getLogger(__name__)
TRAY_KEY = "app.tray"


def app_icon(size: int = 64) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#F2B233"))
    p.setPen(QColor(0, 0, 0, 0))
    p.drawRoundedRect(0, 0, size, size, size * 0.24, size * 0.24)
    p.drawPixmap(int(size * 0.2), int(size * 0.2), icons.pixmap("map-pin", "#1E1604", int(size * 0.6), 2.2))
    p.end()
    return QIcon(pm)


class TrayController(QObject):
    def __init__(self, ctx, window, available: Callable[[], bool] = QSystemTrayIcon.isSystemTrayAvailable) -> None:
        super().__init__(window)
        self.ctx = ctx
        self.window = window
        self._available = available
        self.quitting = False
        self.icon: QSystemTrayIcon | None = None
        self._told = False

    # ---- setting
    def enabled(self) -> bool:
        return (self.ctx.setting(TRAY_KEY, "0") or "0") == "1"

    def available(self) -> bool:
        try:
            return bool(self._available())
        except Exception:  # noqa: BLE001
            return False

    def set_enabled(self, on: bool) -> bool:
        """Persist the choice; returns False (and does not enable) when the OS has no tray."""
        if on and not self.available():
            return False
        self.ctx.set_setting(TRAY_KEY, "1" if on else "0")
        self.apply()
        return True

    # ---- icon
    def _make_icon(self) -> QSystemTrayIcon:
        if self.icon is None:
            self.icon = QSystemTrayIcon(app_icon(), self)
            self.icon.setToolTip(branding.APP_NAME)
            menu = QMenu()
            act_open = QAction(f"Open {branding.APP_NAME}", menu)
            act_open.triggered.connect(self.show_window)
            act_quit = QAction("Quit LeadOutreach (stops schedules)", menu)
            act_quit.triggered.connect(self.quit)
            menu.addAction(act_open)
            menu.addSeparator()
            menu.addAction(act_quit)
            self._menu = menu
            self.icon.setContextMenu(menu)
            self.icon.activated.connect(
                lambda r: self.show_window() if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        return self.icon

    def apply(self) -> None:
        if self.enabled() and self.available():
            self._make_icon().show()
        elif self.icon is not None:
            self.icon.hide()

    def is_active(self) -> bool:
        return bool(self.icon is not None and self.icon.isVisible() and self.enabled())

    def should_hide_on_close(self) -> bool:
        return self.is_active() and not self.quitting

    def hidden_to_tray(self) -> None:
        if not self._told and self.icon is not None:
            self._told = True
            self.icon.showMessage("LeadOutreach is still running", "Scheduled sending continues in the background. "
                                  "Use the tray icon to open or quit LeadOutreach.",
                                  QSystemTrayIcon.MessageIcon.Information, 6000)

    def show_window(self) -> None:
        w = self.window
        w.showNormal()
        w.raise_()
        w.activateWindow()

    def quit(self) -> None:
        self.quitting = True
        QApplication.quit()

    # ---- notifications
    def notify(self, title: str, message: str) -> None:
        """Desktop notification for a problem (auto-pause, failed schedule). Works even with the tray option off."""
        try:
            if not self.available():
                QApplication.alert(self.window, 0)
                return
            ic = self._make_icon()
            was_visible = ic.isVisible()
            if not was_visible:
                ic.show()
            ic.showMessage(title, message[:240], QSystemTrayIcon.MessageIcon.Warning, 15000)
            if not was_visible and not self.enabled():
                QTimer.singleShot(20000, lambda: ic.hide() if not self.enabled() else None)
        except Exception:  # noqa: BLE001
            log.exception("desktop notification failed")
