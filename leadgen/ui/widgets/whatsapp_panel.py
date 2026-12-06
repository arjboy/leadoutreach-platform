"""WhatsApp settings panel: accounts (several can be linked at once), native QR / phone-code linking, test send.

No web view: linking shows a crisp QR code rendered natively, and sending goes through the Baileys engine
(services/whatsapp.py -> services/wa_baileys.py).

Usage (Settings or Outreach page):
    panel = WhatsAppPanel(repo=ctx.repo, session=shared_session)   # session optional - created if None
    runner_send_fn = panel.sender().send_fn                         # for OutreachRunner on a worker thread
"""
from __future__ import annotations

import time
import uuid
from typing import Any

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QSpinBox,
                               QVBoxLayout, QWidget)

from ...services import wa_baileys as wb
from ...services.phone import display_phone, normalize_phone
from ...services.whatsapp import WhatsAppSender, WhatsAppSession
from .base import Card, button, label, set_prop
from .dialogs import ConfirmDialog, PromptDialog
from .limits_card import LimitsCard

try:  # style with the app theme when it exists; plain Qt otherwise
    from .. import theme as _theme
except ImportError:  # pragma: no cover
    _theme = None

CHANNEL = "whatsapp"
NOTICE_KEY = "whatsapp.notice_ack"
NOTICE_TEXT = (
    "<b>Heads-up:</b> sending through an unofficial WhatsApp connection is automation that WhatsApp does not "
    "officially support. Numbers that send many unsolicited messages can be <b>restricted or banned</b>. Keep volume "
    "low (the default is 30/day with 45-120 s gaps), use warm-up on new numbers, only message businesses that "
    "are likely to want your offer, and honour every opt-out."
)
PRIVACY_TEXT = ("Your WhatsApp login stays in this computer's data folder (data/wa_accounts). The engine only talks "
                "to WhatsApp's own servers - nothing is sent to us or anyone else.")
LINK_STEPS = "On your phone open <b>WhatsApp &gt; Settings &gt; Linked devices &gt; Link a device</b>, then scan this code."
ERROR_TEXT = wb.ERROR_TEXT

# account state -> (label, semantic role)
STATUS_VIEW = {
    "logged_out": ("Logged out", "neutral"),
    "starting": ("Connecting...", "info"),
    "qr": ("Scan QR", "warning"),
    "pairing": ("Enter code", "warning"),
    "connecting": ("Connecting...", "info"),
    "connected": ("Connected", "success"),
    "error": ("Error", "danger"),
}
_FALLBACK = {  # (background, foreground) when the theme module is unavailable
    "neutral": ("#E8EAEE", "#4A5260"), "info": ("#E4EDFC", "#2F6FDB"), "warning": ("#FCEBDF", "#B8561F"),
    "success": ("#E2F4EB", "#1E9A61"), "danger": ("#FBE5E7", "#D63D4B"),
}
STEP_TEXT = {"check": "Checking number...", "typing": "Typing...", "sending": "Sending...",
             "sent": "Sent - waiting for delivery...", "delivered": "Delivered ✓"}


def _pill_colors(role: str) -> tuple[str, str]:
    if _theme is not None:
        try:
            return _theme.hex_(_theme.soft_role(role)), _theme.hex_(_theme.fg_role(role))
        except Exception:  # pragma: no cover
            pass
    return _FALLBACK.get(role, _FALLBACK["neutral"])


def make_pill(text: str, state: str) -> QLabel:
    lb = QLabel()
    lb.setObjectName("WaStatusPill")
    lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
    paint_pill(lb, text, state)
    return lb


def paint_pill(lb: QLabel, text: str, state: str) -> None:
    role = STATUS_VIEW.get(state, ("", "neutral"))[1]
    bg, fg = _pill_colors(role)
    lb.setText(f"●  {text}")
    lb.setStyleSheet(f"QLabel#WaStatusPill {{ background: {bg}; color: {fg}; border-radius: 11px; "
                     f"padding: 3px 10px; font-size: 12px; font-weight: 600; }}")


class _AccountRow(QFrame):
    """One linked (or linking) WhatsApp account."""
    setActive = Signal(int)
    rename = Signal(int)
    logout = Signal(int)
    remove = Signal(int)
    reconnect = Signal(int)
    showQr = Signal(int)
    capChanged = Signal(int, int)       # id, cap (0 = no override)

    def __init__(self, acc: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.acc = acc
        aid = acc["id"]
        self.setProperty("card", "true")
        self.setObjectName(f"WaAccount{aid}")
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(10)
        name = label(acc["label"])
        name.setStyleSheet("font-weight: 600;")
        self.name_label = name
        text, _ = STATUS_VIEW.get(acc["state"], ("Unknown", "neutral"))
        self.pill = make_pill(text, acc["state"])
        top.addWidget(name)
        top.addWidget(self.pill)
        if acc["active"]:
            tag = label("Active", "small")
            tag.setObjectName("WaActiveTag")
            top.addWidget(tag)
        top.addStretch(1)
        phone = acc["phone"]
        self.phone_label = label(("+" + phone) if phone else "Not linked yet", "muted")
        top.addWidget(self.phone_label)
        root.addLayout(top)
        if acc["detail"] and acc["state"] in ("error", "logged_out"):
            d = label(acc["detail"], "small", wrap=True)
            root.addWidget(d)

        row = QHBoxLayout()
        row.setSpacing(8)
        state = acc["state"]
        if not acc["active"]:
            b = button("Set active", size="sm")
            b.clicked.connect(lambda: self.setActive.emit(aid))
            row.addWidget(b)
        if state in ("qr", "pairing"):
            b = button("Show QR", size="sm", variant="primary")
            b.clicked.connect(lambda: self.showQr.emit(aid))
            row.addWidget(b)
        if state in ("logged_out", "error"):
            b = button("Link / reconnect", size="sm", variant="primary")
            b.clicked.connect(lambda: self.reconnect.emit(aid))
            row.addWidget(b)
        b = button("Rename", size="sm", variant="ghost")
        b.clicked.connect(lambda: self.rename.emit(aid))
        row.addWidget(b)
        self.btn_logout = button("Log out", size="sm", variant="ghost")
        self.btn_logout.setEnabled(state in ("connected", "connecting", "qr", "pairing", "error"))
        self.btn_logout.clicked.connect(lambda: self.logout.emit(aid))
        row.addWidget(self.btn_logout)
        self.btn_remove = button("Remove", size="sm", variant="ghost")
        self.btn_remove.clicked.connect(lambda: self.remove.emit(aid))
        row.addWidget(self.btn_remove)
        row.addStretch(1)
        row.addWidget(label("Daily cap", "muted"))
        self.cap = QSpinBox()
        self.cap.setRange(0, 1000)
        self.cap.setSpecialValueText("no limit")
        self.cap.setSuffix(" / day")
        self.cap.setMinimumWidth(110)
        self.cap.setValue(int(acc["daily_cap"] or 0))
        self.cap.setToolTip("Optional extra limit for this account, on top of the sending limits below.")
        self.cap.editingFinished.connect(lambda: self.capChanged.emit(aid, self.cap.value()))
        row.addWidget(self.cap)
        if acc.get("sent_today"):
            row.addWidget(label(f"{acc['sent_today']} sent today", "faint"))
        root.addLayout(row)


class WhatsAppPanel(QWidget):
    statusChanged = Signal(str)

    def __init__(self, repo: Any = None, session: WhatsAppSession | None = None, parent: QWidget | None = None,
                 autostart: bool | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WhatsAppPanel")
        self.repo = repo
        self._own_session = session is None
        self.session = session or WhatsAppSession(self, repo=repo)
        self._sender: WhatsAppSender | None = None
        self._test_token = ""
        self._test_started = 0.0
        self._test_step = ""
        self._delivered = False
        self._timings: dict = {}
        self._link_id: int | None = None
        self._qr_data = ""
        self._pair_mode = False
        self._rows: list[_AccountRow] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        # ---- header
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("WhatsApp")
        title.setProperty("role", "h2")
        self.pill = QLabel()
        self.pill.setObjectName("WaStatusPill")
        self.pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.addWidget(title)
        head.addWidget(self.pill)
        head.addStretch(1)
        self.btn_add = button("Add account", "plus", "primary")
        head.addWidget(self.btn_add)
        root.addLayout(head)

        self.detail = label("", "muted", wrap=True)
        root.addWidget(self.detail)

        # ---- one-time honest notice + privacy line
        self.notice = QFrame()
        self.notice.setProperty("notice", "warning")
        nl = QHBoxLayout(self.notice)
        nl.setContentsMargins(12, 10, 12, 10)
        nt = QLabel(NOTICE_TEXT)
        nt.setWordWrap(True)
        nt.setTextFormat(Qt.TextFormat.RichText)
        self.btn_notice = button("Got it", size="sm")
        nl.addWidget(nt, 1)
        nl.addWidget(self.btn_notice, 0, Qt.AlignmentFlag.AlignTop)
        root.addWidget(self.notice)
        self.notice.setVisible(not self._notice_acked())
        self.privacy = label(PRIVACY_TEXT, "small", wrap=True)
        root.addWidget(self.privacy)

        # ---- WhatsApp Web version: pinned; refreshed from WhatsApp's own site when WhatsApp rejects it (automatic unless turned off)
        self.version_box = QFrame()
        self.version_box.setProperty("notice", "warning")
        vl = QHBoxLayout(self.version_box)
        vl.setContentsMargins(12, 10, 12, 10)
        self.version_text = label("WhatsApp did not accept the WhatsApp Web version number built into LeadOutreach. "
                                  "Allow ONE lookup of the current number from WhatsApp's own site (web.whatsapp.com) "
                                  "and retry?", wrap=True)
        self.btn_version = button("Look up and retry", variant="primary", size="sm")
        vl.addWidget(self.version_text, 1)
        vl.addWidget(self.btn_version, 0, Qt.AlignmentFlag.AlignTop)
        self.version_box.hide()
        root.addWidget(self.version_box)

        # ---- linking card (QR / pairing code)
        self.link = Card("Link a WhatsApp account")
        self.link_steps = label(LINK_STEPS, wrap=True, rich=True)
        self.link_steps.setTextFormat(Qt.TextFormat.RichText)
        self.qr_label = QLabel()
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setMinimumSize(300, 300)
        self.qr_label.setStyleSheet("background: #ffffff; border: 1px solid #d0d4db; border-radius: 10px;")
        self.link_msg = label("", "muted", wrap=True)
        self.pair_edit = QLineEdit()
        self.pair_edit.setPlaceholderText("Your number with country code, e.g. 91 98123 45678")
        self.btn_pair_go = button("Get code", variant="primary")
        self.pair_code = QLabel("")
        self.pair_code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pair_code.setStyleSheet("font-size: 28px; font-weight: 700; letter-spacing: 4px;")
        self.pair_help = label("On your phone: WhatsApp &gt; Settings &gt; Linked devices &gt; Link a device &gt; "
                               "<b>Link with phone number instead</b>, then type this code.", wrap=True)
        self.pair_help.setTextFormat(Qt.TextFormat.RichText)
        self.btn_pair_toggle = button("Use phone number instead", variant="ghost", size="sm")
        self.btn_link_cancel = button("Cancel", variant="ghost")
        self.pair_box = QWidget()
        pb = QVBoxLayout(self.pair_box)
        pb.setContentsMargins(0, 0, 0, 0)
        pb.setSpacing(8)
        prow = QHBoxLayout()
        prow.addWidget(self.pair_edit, 1)
        prow.addWidget(self.btn_pair_go)
        pb.addLayout(prow)
        pb.addWidget(self.pair_code)
        pb.addWidget(self.pair_help)
        self.qr_box = QWidget()
        qb = QVBoxLayout(self.qr_box)
        qb.setContentsMargins(0, 0, 0, 0)
        qb.setSpacing(8)
        qb.addWidget(self.link_steps)
        qb.addWidget(self.qr_label, 0, Qt.AlignmentFlag.AlignHCenter)
        self.link.add(self.qr_box)
        self.link.add(self.pair_box)
        self.link.add(self.link_msg)
        lrow = QHBoxLayout()
        lrow.addWidget(self.btn_pair_toggle)
        lrow.addStretch(1)
        lrow.addWidget(self.btn_link_cancel)
        self.link.add(lrow)
        self.link.setVisible(False)
        self.pair_box.setVisible(False)
        root.addWidget(self.link)

        # ---- accounts
        self.accounts_card = Card("Accounts", "Several numbers can be linked at once. The active one is used for "
                                              "test messages; campaigns use it too, or rotate (below).")
        self.rows_host = QWidget()
        self.rows_lay = QVBoxLayout(self.rows_host)
        self.rows_lay.setContentsMargins(0, 0, 0, 0)
        self.rows_lay.setSpacing(8)
        self.empty = label("No WhatsApp account yet. Click \"Add account\" and scan the QR code with your phone.",
                           "muted", wrap=True)
        self.accounts_card.add(self.rows_host)
        self.accounts_card.add(self.empty)
        mode_row = QHBoxLayout()
        mode_row.addWidget(label("Campaign sending", "muted"))
        self.mode = QComboBox()
        self.mode.addItem("Use the active account", "active")
        self.mode.addItem("Rotate between connected accounts", "rotate")
        mode_row.addWidget(self.mode)
        mode_row.addStretch(1)
        self.accounts_card.add(mode_row)
        typing_row = QHBoxLayout()
        typing_row.addWidget(label("Typing pause in campaigns", "muted"))
        self.typing = QComboBox()
        for key in wb.TYPING_MODES[::-1]:
            self.typing.addItem(wb.TYPING_MODE_TEXT[key], key)
        typing_row.addWidget(self.typing)
        typing_row.addStretch(1)
        self.accounts_card.add(typing_row)
        self.version_auto = QCheckBox("If WhatsApp rejects LeadOutreach's built-in version number, fix it automatically by "
                                      "looking up the current one on WhatsApp's site (off = ask me first)")
        self.version_auto.setToolTip("Only when WhatsApp rejects the built-in version number (or when you press 'Look up and retry'), one "
                                     "request goes to web.whatsapp.com, the same site LeadOutreach already talks to. "
                                     "The result is remembered; nothing is sent about you.")
        self.accounts_card.add(self.version_auto)
        self.accounts_card.add(label("Natural is safer for bulk sending: WhatsApp sees a human-like pause before each "
                                     "message. Test messages below are always sent instantly.", "small", wrap=True))
        root.addWidget(self.accounts_card)

        # ---- test message
        test = Card("Send a test message")
        row = QHBoxLayout()
        self.test_phone = QLineEdit()
        self.test_phone.setPlaceholderText("Number with country code, e.g. 91 98123 45678")
        self.test_text = QLineEdit("Test message from LeadOutreach")
        self.btn_test = button("Send test", variant="primary")
        self.btn_cancel = button("Cancel")
        self.btn_cancel.setVisible(False)
        row.addWidget(self.test_phone, 2)
        row.addWidget(self.test_text, 3)
        row.addWidget(self.btn_test)
        row.addWidget(self.btn_cancel)
        test.add(row)
        self.test_result = label("Connect an account to enable test sends.", "small", wrap=True)
        test.add(self.test_result)
        root.addWidget(test)

        # ---- limits (shared card; persists through outreach.Limits)
        self.limits_card = LimitsCard(repo, CHANNEL) if repo is not None else None
        if self.limits_card is not None:
            root.addWidget(self.limits_card)

        # ---- wiring
        self.btn_add.clicked.connect(self.add_account)
        self.btn_notice.clicked.connect(self._ack_notice)
        self.btn_test.clicked.connect(self.send_test)
        self.btn_cancel.clicked.connect(self.cancel_test)
        self.test_phone.returnPressed.connect(self.send_test)
        self.btn_pair_toggle.clicked.connect(self._toggle_pair)
        self.btn_pair_go.clicked.connect(self._request_code)
        self.btn_link_cancel.clicked.connect(self.cancel_link)
        self.mode.currentIndexChanged.connect(lambda _i: self.session.set_send_mode(self.mode.currentData()))
        self.typing.currentIndexChanged.connect(lambda _i: self.session.set_typing_mode(self.typing.currentData()))
        self.version_auto.toggled.connect(lambda on: self.session.set_version_fetch_mode("auto" if on else "off"))
        self.btn_version.clicked.connect(self._lookup_version)
        s = self.session
        s.statusChanged.connect(self._on_status)
        s.detailChanged.connect(self._on_detail)
        s.accountsChanged.connect(self.refresh_accounts)
        s.accountStatusChanged.connect(self._on_account_status)
        s.qrChanged.connect(self._update_link)
        s.pairCodeReady.connect(self._on_pair_code)
        s.actionFailed.connect(self._on_action_failed)
        s.sendProgress.connect(self._on_progress)
        s.sendFinished.connect(self._on_send_finished)
        s.sendTimings.connect(self._on_timings)
        if _theme is not None:
            try:
                _theme.on_change(lambda *_: (self._paint_pill(), self.refresh_accounts()), self)
            except Exception:  # pragma: no cover - theme API drift must not break the panel
                pass
        self._tick = QTimer(self)
        self._tick.setInterval(250)
        self._tick.timeout.connect(self._tick_test)

        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(1 if self.session.send_mode() == "rotate" else 0)
        self.mode.blockSignals(False)
        self.typing.blockSignals(True)
        self.typing.setCurrentIndex(max(0, self.typing.findData(self.session.typing_mode())))
        self.typing.blockSignals(False)
        self.version_auto.blockSignals(True)
        self.version_auto.setChecked(self.session.version_fetch_mode() == "auto")
        self.version_auto.blockSignals(False)
        self.refresh_accounts()
        self._on_status(self.session.status)
        self._on_detail(self.session.detail)
        if autostart is None:
            autostart = self.session.has_saved_login()
        if autostart:
            self.session.start()

    # ------------------------------------------------------------------ building blocks
    def sender(self) -> WhatsAppSender:
        """Shared send_fn adapter for OutreachRunner (call ``send_fn`` from any worker thread)."""
        if self._sender is None:
            self._sender = WhatsAppSender(self.session, parent=self)
        return self._sender

    # ------------------------------------------------------------------ status
    def _paint_pill(self) -> None:
        st = self.session.status
        text, _ = STATUS_VIEW.get(st, ("Unknown", "neutral"))
        if st == "connected" and self.session.me:
            text = f"Connected as {display_phone(self.session.me, self._cc())}"
        paint_pill(self.pill, text, st)

    def pill_text(self) -> str:
        return self.pill.text().replace("●", "").strip()

    def _on_status(self, status: str) -> None:
        self._paint_pill()
        if not self._test_token:
            self._sync_test_enabled()
        self.statusChanged.emit(status)

    def _on_detail(self, detail: str) -> None:
        self.detail.setText(detail or "")
        self.detail.setVisible(bool(detail) and self.session.status in ("error",))
        self._paint_pill()

    def _on_action_failed(self, msg: str) -> None:
        self.link_msg.setText(msg)
        self.detail.setText(msg)
        self.detail.setVisible(True)

    def _sync_test_enabled(self) -> None:
        ok = self.session.is_connected()
        self.btn_test.setEnabled(ok and not self._test_token)
        if not self._test_token:
            self.test_result.setText("Ready." if ok else "Connect an account to enable test sends.")

    # ------------------------------------------------------------------ accounts
    def refresh_accounts(self) -> None:
        accs = self.session.accounts()
        for r in self._rows:
            self.rows_lay.removeWidget(r)
            r.setParent(None)
            r.deleteLater()
        self._rows = []
        for a in accs:
            r = _AccountRow(a)
            r.setActive.connect(self.session.set_active)
            r.rename.connect(self._rename)
            r.logout.connect(self._logout)
            r.remove.connect(self._remove)
            r.reconnect.connect(self._reconnect)
            r.showQr.connect(self._show_link)
            r.capChanged.connect(lambda i, c: self.session.set_daily_cap(i, c or None))
            self.rows_lay.addWidget(r)
            self._rows.append(r)
        self.empty.setVisible(not accs)
        self._outdated = [a["id"] for a in accs if a.get("version_outdated")]
        self.version_box.setVisible(bool(self._outdated))
        self._update_link()

    def _lookup_version(self) -> None:
        """The user allowed ONE lookup of the WhatsApp Web version number: reconnect with it."""
        for aid in list(getattr(self, "_outdated", [])):
            self.session.connect_account(aid, fetch_version=True)
        self.version_box.hide()

    def _on_account_status(self, aid: int, state: str) -> None:
        if self._link_id == aid and state == "connected":
            self.link_msg.setText("Connected.")
            QTimer.singleShot(600, self._close_link_if_done)
        self._update_link()

    def _close_link_if_done(self) -> None:
        a = self.session.account(self._link_id) if self._link_id is not None else None
        if a is None or a["state"] == "connected":
            self._link_id = None
            self._update_link()

    def add_account(self) -> None:
        n = len(self.session.accounts()) + 1
        label_text = PromptDialog.ask(self, "Add a WhatsApp account", "Give it a name so you can tell your numbers "
                                      "apart (e.g. \"Sales phone\").", placeholder="Account name",
                                      confirm_text="Continue", value=f"Account {n}", icon="message")
        if label_text is None:
            return
        try:
            self._link_id = self.session.add_account(label_text)
        except ValueError as exc:                          # a plan limit (whatsapp_accounts) refused it
            from .dialogs import AlertDialog
            AlertDialog.show(self, "Can't add another account", str(exc))
            return
        self._pair_mode = False
        self.pair_code.setText("")
        self._update_link()

    def _show_link(self, aid: int) -> None:
        self._link_id = aid
        self._update_link()

    def _reconnect(self, aid: int) -> None:
        self._link_id = aid
        self._pair_mode = False
        self.pair_code.setText("")
        self.session.connect_account(aid)
        self._update_link()

    def cancel_link(self) -> None:
        aid, self._link_id = self._link_id, None
        if aid is not None:
            a = self.session.account(aid)
            if a is not None and a["state"] != "connected" and not a["phone"]:
                self.session.remove_account(aid)        # never linked: don't leave an empty account behind
            else:
                self.session.disconnect_account(aid)
        self._update_link()

    def _rename(self, aid: int) -> None:
        a = self.session.account(aid)
        name = PromptDialog.ask(self, "Rename account", placeholder="Account name", value=a["label"] if a else "")
        if name:
            self.session.rename_account(aid, name)

    def _logout(self, aid: int) -> None:
        a = self.session.account(aid)
        who = a["label"] if a else "this account"
        if ConfirmDialog.ask(self, f"Log out {who}?", "This unlinks the number from LeadOutreach and deletes its saved "
                             "login from this computer. You can also remove the device under Linked devices on your "
                             "phone. Other accounts are not affected.", "Log out", danger=True):
            self.session.logout_account(aid)

    def _remove(self, aid: int) -> None:
        a = self.session.account(aid)
        who = a["label"] if a else "this account"
        if ConfirmDialog.ask(self, f"Remove {who}?", "The account is logged out and removed from the list, and only "
                             "its saved login is deleted from this computer. Other accounts are not affected.",
                             "Remove account", danger=True):
            if self._link_id == aid:
                self._link_id = None
            self.session.remove_account(aid)

    # ------------------------------------------------------------------ linking (QR / phone code)
    def _update_link(self) -> None:
        aid = self._link_id
        a = self.session.account(aid) if aid is not None else None
        if a is None or a["state"] == "connected" and not self.link_msg.text():
            self.link.setVisible(False)
            return
        self.link.setVisible(True)
        self.link.title_label.setText(f"Link \"{a['label']}\"")
        state = a["state"]
        qr = a.get("qr") or ""
        if qr and qr != self._qr_data:
            self._qr_data = qr
            self._render_qr(qr)
        if state == "connected":
            self.link_msg.setText("Connected.")
        elif state in ("starting", "connecting") and not qr:
            self.link_msg.setText("Getting a fresh QR code from WhatsApp...")
        elif state == "qr":
            self.link_msg.setText("The code refreshes automatically. Waiting for you to scan it...")
        elif state == "pairing":
            self.link_msg.setText("Waiting for you to enter the code on your phone...")
        elif state in ("error", "logged_out"):
            self.link_msg.setText(a["detail"] or "Not connected.")
        self.qr_box.setVisible(not self._pair_mode)
        self.pair_box.setVisible(self._pair_mode)
        self.btn_pair_toggle.setText("Show the QR code instead" if self._pair_mode else "Use phone number instead")
        if a.get("pair_code"):
            self.pair_code.setText(a["pair_code"])

    def _render_qr(self, data: str) -> None:
        try:
            dpr = self.devicePixelRatioF()
            png = wb.qr_png_fit(data, int(280 * dpr))
            pm = QPixmap()
            pm.loadFromData(png, "PNG")
            pm.setDevicePixelRatio(dpr)
            self.qr_label.setPixmap(pm)
        except Exception as e:  # noqa: BLE001
            self.qr_label.setText(f"Could not draw the QR code ({type(e).__name__}).")

    def qr_pixmap(self) -> QPixmap | None:
        pm = self.qr_label.pixmap()
        return None if pm is None or pm.isNull() else pm

    def _toggle_pair(self) -> None:
        self._pair_mode = not self._pair_mode
        self._update_link()

    def _request_code(self) -> None:
        phone = normalize_phone(self.pair_edit.text(), self._cc())
        if not phone or self._link_id is None:
            self.link_msg.setText("Enter your phone number with country code.")
            return
        self.link_msg.setText("Asking WhatsApp for a code...")
        self.session.request_pair_code(self._link_id, phone)

    def _on_pair_code(self, aid: int, code: str) -> None:
        if aid == self._link_id:
            self.pair_code.setText(code)
            self.link_msg.setText("Enter this code on your phone.")

    # ------------------------------------------------------------------ notice
    def _notice_acked(self) -> bool:
        return bool(self.repo is not None and self.repo.get_setting(NOTICE_KEY) == "1")

    def _ack_notice(self) -> None:
        if self.repo is not None:
            self.repo.set_setting(NOTICE_KEY, "1")
        self.notice.hide()

    def _cc(self) -> str:
        if self.repo is not None:
            return self.repo.get_setting("default_country_code", "91") or "91"
        return "91"

    # ------------------------------------------------------------------ test send
    def send_test(self) -> None:
        if self._test_token:
            return
        if not self.session.is_connected():
            self.test_result.setText(wb.human("not_connected"))
            return
        phone = normalize_phone(self.test_phone.text(), self._cc())
        if not phone:
            self.test_result.setText("Enter a valid phone number (with country code if outside the default).")
            return
        text = self.test_text.text().strip()
        if not text:
            self.test_result.setText(wb.human("empty_message"))
            return
        self._test_token = f"test-{uuid.uuid4().hex[:8]}"
        self._test_started = time.monotonic()
        self._test_step = "check"
        self._delivered = False
        self._timings = {}
        self.btn_test.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self._tick.start()
        self._tick_test()
        self.session.send_message(self._test_token, phone, text)

    def _tick_test(self) -> None:
        if not self._test_token:
            return
        el = int(time.monotonic() - self._test_started)
        self.test_result.setText(f"{STEP_TEXT.get(self._test_step, 'Working...')}  ({el}s)")

    def _on_progress(self, token: str, step: str) -> None:
        if token != self._test_token:
            return
        self._test_step = step
        if step == "delivered":
            self._delivered = True
        self._tick_test()

    def cancel_test(self) -> None:
        if not self._test_token:
            return
        self.session.cancel_send(self._test_token)
        self._end_test("Cancelled. (If it was already being sent it may still arrive.)")

    def _end_test(self, text: str) -> None:
        self._test_token = ""
        self._tick.stop()
        self.btn_cancel.setVisible(False)
        self.btn_test.setEnabled(self.session.is_connected())
        self.test_result.setText(text)

    def _on_timings(self, token: str, timings: dict) -> None:
        if token == self._test_token:
            self._timings = dict(timings or {})

    @staticmethod
    def timing_text(t: dict) -> str:
        """'check 310 ms | typing 0 ms | send + ack 820 ms | total 1.2 s' (empty when nothing was measured)."""
        if not t:
            return ""

        def ms(v) -> str:
            v = int(v or 0)
            return f"{v} ms" if v < 1000 else f"{v / 1000:.1f} s"
        bits = []
        if "check_ms" in t:
            bits.append(f"check {ms(t['check_ms'])}")
        bits.append(f"typing {ms(t.get('typing_ms', 0))}")
        bits.append(f"send + ack {ms(t.get('send_ms', 0))}")
        bits.append(f"total {ms(t.get('total_ms', 0))}")
        return " · ".join(bits)

    def _on_send_finished(self, token: str, ok: bool, error: str) -> None:
        if token != self._test_token:
            return
        el = time.monotonic() - self._test_started
        tt = self.timing_text(self._timings)
        tt = f"  [{tt}]" if tt else ""
        if ok:
            if self._delivered:
                self._end_test(f"Delivered ✓  ({el:.1f}s){tt}")
            else:
                self._end_test(f"Sent ✓  ({el:.1f}s){tt}. Not confirmed as delivered yet - the phone may be offline.")
        else:
            self._end_test("Not sent: " + wb.human(error or "send_failed"))

    # ------------------------------------------------------------------ teardown
    def shutdown(self) -> None:
        """Call on app exit (the shared session is shut down by the runtime; a private one here)."""
        self._tick.stop()
        if self._own_session:
            self.session.shutdown()
