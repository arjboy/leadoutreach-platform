"""Settings > WhatsApp: embeds the WhatsApp panel on the ONE shared session.

The panel (and its Chromium view) is built the first time the section is shown, never at startup.
"""
from __future__ import annotations

from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from . import registry, runtime


class WhatsAppSettings(QWidget):
    def __init__(self, ctx) -> None:
        super().__init__()
        self.ctx = ctx
        self.panel = None
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.addStretch(1)

    def ensure(self):
        """Build the panel on first use (starts the session only if a saved login exists)."""
        if self.panel is None:
            from .widgets.whatsapp_panel import WhatsAppPanel

            rt = runtime.of(self.ctx)
            self.panel = WhatsAppPanel(repo=self.ctx.repo, session=rt.whatsapp_session(), parent=self)
            rt.panels.append(self.panel)
            self.panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
            self.lay.insertWidget(0, self.panel)
        return self.panel

    def showEvent(self, e) -> None:  # noqa: N802
        self.ensure()
        super().showEvent(e)


def create(ctx) -> WhatsAppSettings:
    return WhatsAppSettings(ctx)


registry.register_settings_section("whatsapp", "WhatsApp", "message", create, 40)
