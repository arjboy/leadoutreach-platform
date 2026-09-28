"""Settings > Email accounts: the accounts panel plus the email sending limits."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from . import registry
from .widgets.base import Card, label
from .widgets.email_accounts_panel import EmailAccountsPanel
from .widgets.limits_card import LimitsCard


class EmailSettings(QWidget):
    def __init__(self, ctx) -> None:
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)
        card = Card(padding=20, spacing=10)
        self.panel = EmailAccountsPanel(repo=ctx.repo)
        card.add(self.panel)
        for name, variant in (("add_btn", "primary"), ("google_btn", None), ("test_btn", None), ("test_mail_btn", None)):
            b = getattr(self.panel, name, None)
            if b is not None and variant:
                b.setProperty("variant", variant)
            if b is not None:
                b.setCursor(Qt.CursorShape.PointingHandCursor)
        if getattr(self.panel, "google_btn", None) is not None:
            from .widgets.plan_widgets import lock_widget
            lock_widget(ctx, self.panel.google_btn, "google_signin", icon=False)
        lay.addWidget(card)
        self.limits = LimitsCard(ctx.repo, "email")
        lay.addWidget(self.limits)
        lay.addWidget(label("Every email carries an opt-out line and a List-Unsubscribe header. Addresses on the "
                            "do-not-contact list are never emailed.", "faint", wrap=True))
        lay.addStretch(1)
        self.panel.accounts_changed.connect(lambda: ctx.settingsChanged.emit("email_accounts"))


def create(ctx) -> EmailSettings:
    return EmailSettings(ctx)


registry.register_settings_section("email", "Email accounts", "mail", create, 50)
