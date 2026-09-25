"""The one switch for anonymous usage data (Settings > General > Privacy and the activation card).

Default ON (owner decision), honest about what is sent: a short label and a collapsed "What's shared?" line."""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ... import usage_setting
from .base import button, label
from .switch import Switch

HELP_TEXT = usage_setting.WHATS_SHARED


class UsageSharingToggle(QWidget):
    def __init__(self, ctx) -> None:
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.box = Switch(usage_setting.LABEL)
        self.box.setChecked(usage_setting.is_enabled(ctx.repo))
        self.box.setAccessibleName(usage_setting.LABEL)
        self.box.toggled.connect(self._changed)
        lay.addWidget(self.box)
        row = QHBoxLayout()
        row.setContentsMargins(52, 0, 0, 0)          # lines up with the switch label
        self.more = button("What's shared?", None, "link", "sm")
        self.more.setCheckable(True)
        self.more.toggled.connect(lambda on: self.help.setVisible(on))
        row.addWidget(self.more)
        row.addStretch(1)
        lay.addLayout(row)
        self.help = label(HELP_TEXT, "small", wrap=True)
        self.help.setContentsMargins(52, 0, 0, 0)
        self.help.hide()
        lay.addWidget(self.help)

        ctx.settingsChanged.connect(self._sync)      # several copies of this switch stay in step (one setting)

    def _sync(self, key: str) -> None:
        if key == usage_setting.SETTING_KEY:
            on = usage_setting.is_enabled(self.ctx.repo)
            if self.box.isChecked() != on:
                self.box.blockSignals(True)
                self.box.setChecked(on)
                self.box.blockSignals(False)

    def _changed(self, on: bool) -> None:
        self.ctx.set_setting(usage_setting.SETTING_KEY, "1" if on else "0")
