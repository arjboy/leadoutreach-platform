"""Account chips for the Outreach header: every account of a channel with its status, a menu to switch / log out /
remove it, a 'rotate between accounts' toggle and a 'Manage accounts' shortcut to the full Settings panels."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAction, QPainter
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QMenu, QSizePolicy, QWidget

from ...services.accounts import AccountInfo
from .. import runtime, theme
from .badge import paint_pill, pill_width
from .base import FlowLayout, button, label, plain_tip
from .dialogs import ConfirmDialog

CHANNEL_NAME = {"whatsapp": "WhatsApp", "email": "Email"}
ROLE_BY_STATUS = {
    "connected": "success", "ok": "success", "starting": "info", "connecting": "info", "qr": "warning",
    "pairing": "warning", "needs_reauth": "warning", "paused": "warning", "logged_out": "danger", "error": "danger",
    "disconnected": "neutral",
}


class AccountChip(QWidget):
    """A pill showing status colour + account name; click opens the account menu."""
    clicked = Signal()

    def __init__(self, acct: AccountInfo, selected: bool = False) -> None:
        super().__init__()
        self.acct = acct
        self.selected = selected
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setToolTip(plain_tip(f"{acct.label}: {acct.status_text}" + (f"  ·  {acct.address}" if acct.address else "")))
        theme.on_change(lambda *_: self.update(), self)

    def text(self) -> str:
        a = self.acct
        star = "★ " if a.active else ""
        return f"{star}{a.label}  ·  {a.status_text}"

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(pill_width(self.text(), True) + 18, 30)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(theme.c("border_strong" if self.selected else "border"))
        p.setBrush(theme.c("surface"))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 14, 14)
        paint_pill(p, 8, self.height() / 2, self.text(), ROLE_BY_STATUS.get(self.acct.status, "neutral"), True)
        p.end()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class AccountChips(QFrame):
    """One row per channel: 'Accounts  [chip] [chip]  [x] Rotate  Manage accounts'."""
    changed = Signal()

    def __init__(self, ctx, channel: str) -> None:
        super().__init__()
        self.ctx, self.channel = ctx, channel
        self.rt = runtime.of(ctx)
        self.setProperty("card", "flat")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 12, 8)
        lay.setSpacing(10)
        self.title = label("Accounts", "small")
        lay.addWidget(self.title, 0, Qt.AlignmentFlag.AlignVCenter)
        holder = QWidget()
        self.flow = FlowLayout(holder, 8)
        lay.addWidget(holder, 1)
        self.empty = label(f"No {CHANNEL_NAME[channel]} account yet.", "muted")
        lay.addWidget(self.empty)
        self.rotate = QCheckBox("Rotate between accounts")
        self.rotate.setToolTip("Send round-robin through every connected account. Each account keeps its own daily "
                               "limit and warm-up; capped, paused or disconnected accounts are skipped.")
        self.rotate.toggled.connect(self._rotate_toggled)
        lay.addWidget(self.rotate)
        from .plan_widgets import lock_widget
        lock_widget(ctx, self.rotate, "rotation", icon=False)
        self.b_manage = button("Manage accounts", "sliders", "ghost", "sm")
        self.b_manage.clicked.connect(lambda: ctx.navigate("settings", section=channel))
        lay.addWidget(self.b_manage)
        self.chips: list[AccountChip] = []
        self.rt.accountsChanged.connect(lambda c: self.refresh() if c == channel else None)
        ctx.settingsChanged.connect(lambda k: self.refresh() if k in ("email_accounts", "email_default_account") else None)
        self.refresh()

    # ---- state
    def refresh(self) -> None:
        for c in self.chips:
            self.flow.takeAt(0)
            c.setParent(None)
            c.deleteLater()
        self.chips = []
        accs = self.rt.accounts(self.channel)
        for a in accs:
            chip = AccountChip(a)
            chip.clicked.connect(lambda ch=chip: self._menu(ch))
            self.flow.addWidget(chip)
            self.chips.append(chip)
        self.empty.setVisible(not accs)
        self.rotate.setVisible(len(accs) > 1)
        self.rotate.blockSignals(True)
        self.rotate.setChecked(self.rt.rotate_enabled(self.channel))
        self.rotate.blockSignals(False)
        self.b_manage.setText("Manage accounts" if accs else "Add an account")
        self.flow.invalidate()
        self.updateGeometry()

    def _rotate_toggled(self, on: bool) -> None:
        self.rt.set_rotate(self.channel, on)
        self.changed.emit()

    # ---- per-account menu
    def _menu(self, chip: AccountChip) -> None:
        a = chip.acct
        m = QMenu(self)
        wa = self.channel == "whatsapp"
        act_switch = QAction(("Use as active account" if wa else "Use as default account") +
                             (" (already)" if a.active else ""), m)
        act_switch.setEnabled(not a.active)
        act_switch.triggered.connect(lambda: self.switch(a))
        m.addAction(act_switch)
        if wa and a.status in ("logged_out", "error", "disconnected"):
            m.addAction("Reconnect").triggered.connect(lambda: self.reconnect(a))
        if a.status in ("needs_reauth",):
            m.addAction("Sign in again (Settings)").triggered.connect(
                lambda: self.ctx.navigate("settings", section="email"))
        m.addSeparator()
        m.addAction("Log out" if wa else "Sign out (forget password)").triggered.connect(lambda: self.logout(a))
        rm = m.addAction("Remove account")
        rm.triggered.connect(lambda: self.remove(a))
        m.popup(chip.mapToGlobal(QPoint(0, chip.height() + 4)))
        self._last_menu = m

    def switch(self, a: AccountInfo) -> None:
        self.rt.switch_account(self.channel, a.id)
        self.ctx.toast(f"{a.label} is now the {'active' if self.channel == 'whatsapp' else 'default'} account", "success")
        self.refresh()
        self.changed.emit()

    def reconnect(self, a: AccountInfo) -> None:
        try:
            self.rt.whatsapp_session().connect_account(int(a.id))
        except Exception as e:  # noqa: BLE001
            self.ctx.toast(f"Could not reconnect: {e}", "danger")

    def logout(self, a: AccountInfo, confirm: bool = True) -> None:
        wa = self.channel == "whatsapp"
        if confirm and not ConfirmDialog.ask(
                self, f"{'Log out' if wa else 'Sign out'} {a.label}?",
                ("This logs the number out of LeadOutreach and deletes ONLY this account's saved login. You can link it "
                 "again later with a QR code." if wa else
                 "LeadOutreach forgets the saved password / token for this account. You will have to sign in again to "
                 "send with it."), "Log out" if wa else "Sign out", danger=True):
            return
        self.rt.logout_account(self.channel, a.id)
        self.ctx.toast(f"{a.label} logged out" if wa else f"{a.label} signed out", "info")
        self.refresh()
        self.changed.emit()

    def remove(self, a: AccountInfo, confirm: bool = True) -> None:
        if confirm and not ConfirmDialog.ask(
                self, f"Remove {a.label}?",
                "The account is removed from LeadOutreach" + (" and its saved login is deleted. Other accounts are not "
                                                         "touched." if self.channel == "whatsapp" else
                                                         ", including its saved password / token."), "Remove",
                danger=True):
            return
        self.rt.remove_account(self.channel, a.id)
        self.ctx.toast(f"{a.label} removed", "info")
        self.refresh()
        self.changed.emit()
