"""Settings > General > Privacy: 'Receive live announcements' (setting `live_announcements`, default on).

Turning it off closes the live connection to the license server at once (the AnnouncementCenter listens to the
setting); the app then falls back to the normal check about every hour."""
from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from ...services import live_announcements as la
from .switch import Switch

LABEL = "Receive live announcements"


class LiveAnnouncementsToggle(QWidget):
    def __init__(self, ctx) -> None:
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.box = Switch(LABEL)
        self.box.setChecked(la.is_enabled(ctx.repo))
        self.box.setAccessibleName(LABEL)
        self.box.toggled.connect(self._changed)
        lay.addWidget(self.box)
        ctx.settingsChanged.connect(self._sync)
        from .plan_widgets import lock_widget
        lock_widget(ctx, self.box, "live_announcements", icon=False)

    def _sync(self, key: str) -> None:
        if key == la.SETTING_KEY:
            on = la.is_enabled(self.ctx.repo)
            if self.box.isChecked() != on:
                self.box.blockSignals(True)
                self.box.setChecked(on)
                self.box.blockSignals(False)

    def _changed(self, on: bool) -> None:
        self.ctx.set_setting(la.SETTING_KEY, "1" if on else "0")
