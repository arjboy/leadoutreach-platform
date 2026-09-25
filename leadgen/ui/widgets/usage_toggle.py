"""Settings > General > Privacy: the one switch for anonymous usage counts (default ON, honest about what is sent)."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QVBoxLayout, QWidget

from ... import usage_setting
from .base import label

HELP_TEXT = ("Every few hours the license check can also send simple numbers: how often you open LeadGen, how many "
             "leads, projects and accounts you have, and how many messages were sent or failed. Counts only - never "
             "lead names, phone numbers, email addresses or message text. Turn this off and only the license check "
             "itself is sent.")


class UsageSharingToggle(QWidget):
    def __init__(self, ctx) -> None:
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.box = QCheckBox("Share anonymous usage counts")
        self.box.setChecked(usage_setting.is_enabled(ctx.repo))
        self.box.toggled.connect(self._changed)
        lay.addWidget(self.box)
        lay.addWidget(label(HELP_TEXT, "small", wrap=True))

    def _changed(self, on: bool) -> None:
        self.ctx.set_setting(usage_setting.SETTING_KEY, "1" if on else "0")
