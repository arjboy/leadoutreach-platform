"""The two opt-in background switches: keep running in the system tray, start with Windows."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QVBoxLayout, QWidget

from ...services import autostart
from .base import label


class BackgroundToggles(QWidget):
    def __init__(self, ctx) -> None:
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.tray = QCheckBox("Keep running in the system tray")
        self.tray.setToolTip("Off by default. Closing the window hides LeadOutreach to the tray so schedules keep "
                             "running; use the tray icon to quit.")
        self.win = QCheckBox("Start LeadOutreach with Windows")
        self.win.setToolTip("Off by default. Adds one entry to your Windows start-up list (current user only); "
                            "switching this off removes it.")
        self.hint = label("", "small", wrap=True)
        self.hint.hide()
        for w in (self.tray, self.win):
            lay.addWidget(w)
        lay.addWidget(self.hint)
        self.tray.setChecked((ctx.setting("app.tray", "0") or "0") == "1")
        self.win.setChecked(autostart.is_enabled())
        self.win.setEnabled(autostart.supported())
        self.tray.toggled.connect(self._tray)
        self.win.toggled.connect(self._win)

    def _tray(self, on: bool) -> None:
        t = getattr(self.ctx, "tray", None)
        if t is None:
            self.ctx.set_setting("app.tray", "1" if on else "0")
            return
        if not t.set_enabled(on):
            self.tray.blockSignals(True)
            self.tray.setChecked(False)
            self.tray.blockSignals(False)
            self.hint.setText("This computer has no system tray available.")
            self.hint.show()
        else:
            self.hint.setText("")

    def _win(self, on: bool) -> None:
        if not autostart.set_enabled(on):
            self.win.blockSignals(True)
            self.win.setChecked(autostart.is_enabled())
            self.win.blockSignals(False)
            self.hint.setText("Could not change the Windows start-up entry.")
            self.hint.show()
        else:
            self.hint.setText("")
