"""Settings > General > Privacy: 'Receive live announcements' (setting `live_announcements`, default on).

Turning it off closes the live connection to the license server at once (the AnnouncementCenter listens to the
setting); the app then falls back to the normal check about every hour."""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ...services import live_announcements as la
from .base import button, label
from .switch import Switch

LABEL = "Receive live announcements"
HELP_TEXT = ("Keeps a light connection to the license server while the app is open so announcements arrive within "
             "seconds; turning it off falls back to checks about every hour.")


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
        row = QHBoxLayout()
        row.setContentsMargins(52, 0, 0, 0)
        self.more = button("What's this?", None, "link", "sm")
        self.more.setCheckable(True)
        self.more.toggled.connect(lambda on: self.help.setVisible(on))
        row.addWidget(self.more)
        row.addStretch(1)
        lay.addLayout(row)
        self.help = label(HELP_TEXT, "small", wrap=True)
        self.help.setContentsMargins(52, 0, 0, 0)
        self.help.hide()
        lay.addWidget(self.help)
        ctx.settingsChanged.connect(self._sync)

    def _sync(self, key: str) -> None:
        if key == la.SETTING_KEY:
            on = la.is_enabled(self.ctx.repo)
            if self.box.isChecked() != on:
                self.box.blockSignals(True)
                self.box.setChecked(on)
                self.box.blockSignals(False)

    def _changed(self, on: bool) -> None:
        self.ctx.set_setting(la.SETTING_KEY, "1" if on else "0")
