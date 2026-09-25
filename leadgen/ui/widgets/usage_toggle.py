"""The one switch for anonymous usage data (Settings > General > Privacy and the activation card).

Default ON (owner decision). Just the switch and its one-line label; the full disclosure lives in the privacy policy."""
from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from ... import usage_setting
from .switch import Switch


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
