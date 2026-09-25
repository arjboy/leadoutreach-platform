"""Privacy notice + honest limits (top of the Outreach page and Settings > About).

The wording is the promise in docs/SPEC.md (Milestone O item 6) and docs/PRIVACY.md; ``tests/test_privacy_audit.py``
keeps the code honest about it (no telemetry, every network call listed)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import icons, theme
from .base import button, label

PROMISE_TEXT = (
    "Everything is stored locally on this computer (leads, messages, projects, accounts, settings) in the LeadOutreach "
    "data folder, and everything stays on this computer except the license check and anonymous usage data (counts "
    "only, never lead or message content). You can turn off usage data sharing in Settings. LeadOutreach has no user "
    "account and no ads, and we never see, keep or sell your leads or messages. Data also leaves your computer when "
    "YOU search Google Maps or send messages through your own WhatsApp/email accounts. Email passwords/tokens are "
    "kept in Windows Credential Manager. WhatsApp login sessions are saved inside the data folder - never share or "
    "zip that folder."
)
SHORT_TEXT = ("Your leads and messages stay on this computer. Only the license check and anonymous usage data (which "
              "you can turn off in Settings) go online.")
LIMITS_TITLE = "Honest limits"
LIMITS_TEXT = (
    "WhatsApp automation is unofficial: WhatsApp can restrict a number that sends many unsolicited messages, and it "
    "can stop working when WhatsApp changes. Email providers cap how much you can send (Gmail and others). LeadOutreach is "
    "engineered to fail safe — it never retries a message it is unsure about, and it pauses and tells you when "
    "something looks wrong — but it cannot guarantee delivery. Keep volume low, warm new numbers up, and honour "
    "every opt-out."
)
COLLAPSED_KEY = "ui.privacy_collapsed"


class PrivacyPanel(QFrame):
    """Card with a lock, the promise, and an expandable 'Honest limits' section. Collapses to one line."""
    collapsedChanged = Signal(bool)

    def __init__(self, ctx=None, collapsible: bool = True, show_limits: bool = True) -> None:
        super().__init__()
        self.ctx = ctx
        self.collapsible = collapsible
        self.show_limits = show_limits
        self.setProperty("card", True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 14, 12)
        lay.setSpacing(12)
        self.icon = QLabel()
        self.icon.setFixedSize(34, 34)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(4)
        head = QHBoxLayout()
        self.title = label("Private by design", "h3")
        head.addWidget(self.title)
        head.addStretch(1)
        col.addLayout(head)
        self.text = label(PROMISE_TEXT, "muted", wrap=True)
        col.addWidget(self.text)
        self.short = label(SHORT_TEXT, "muted", wrap=True)
        col.addWidget(self.short)
        self.limits_box = QWidget()
        lb = QVBoxLayout(self.limits_box)
        lb.setContentsMargins(0, 6, 0, 0)
        lb.setSpacing(3)
        lb.addWidget(label(LIMITS_TITLE, "h3"))
        lb.addWidget(label(LIMITS_TEXT, "muted", wrap=True))
        col.addWidget(self.limits_box)
        lay.addLayout(col, 1)
        self.toggle = button("Hide", "chevron-up", "ghost", "sm")
        self.toggle.setVisible(collapsible)
        self.toggle.clicked.connect(lambda: self.set_collapsed(not self.collapsed))
        lay.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignTop)
        self.limits_box.setVisible(show_limits)
        self.collapsed = False
        if collapsible and ctx is not None and (ctx.setting(COLLAPSED_KEY, "") or "") == "1":
            self.collapsed = True
        self._apply()
        theme.on_change(lambda *_: self._paint_icon(), self)

    def _paint_icon(self) -> None:
        self.icon.setPixmap(icons.pixmap("lock", theme.fg_role("success"), 18))
        self.icon.setStyleSheet(f"background: {theme.hex_(theme.soft_role('success'))}; border-radius: 10px;")

    def set_collapsed(self, on: bool) -> None:
        self.collapsed = bool(on)
        if self.ctx is not None:
            self.ctx.set_setting(COLLAPSED_KEY, "1" if on else "0")
        self._apply()
        self.collapsedChanged.emit(self.collapsed)

    def _apply(self) -> None:
        c = self.collapsed and self.collapsible
        self.text.setVisible(not c)
        self.limits_box.setVisible(self.show_limits and not c)
        self.short.setVisible(c)
        self.toggle.setText("Details" if c else "Hide")
        self._paint_icon()
        self.updateGeometry()
