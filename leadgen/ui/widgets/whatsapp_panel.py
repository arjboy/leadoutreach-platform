"""Self-contained WhatsApp panel: login (embedded WhatsApp Web), status pill, test send, sending limits.

Usage (Settings or Outreach page):
    panel = WhatsAppPanel(repo=ctx.repo, session=shared_session)   # session optional - created if None
    runner_send_fn = panel.sender().send_fn                         # for OutreachRunner on a worker thread
"""
from __future__ import annotations

import uuid
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QSpinBox, QVBoxLayout, QWidget)
from PySide6.QtWebEngineWidgets import QWebEngineView

from ...services.outreach import Limits
from ...services.phone import display_phone, normalize_phone
from ...services.whatsapp import WhatsAppSender, WhatsAppSession

try:  # style with the app theme when it exists; plain Qt otherwise
    from .. import theme as _theme
except ImportError:  # pragma: no cover
    _theme = None

CHANNEL = "whatsapp"
NOTICE_KEY = "whatsapp.notice_ack"
NOTICE_TEXT = (
    "<b>Heads-up:</b> sending through WhatsApp Web is automation that WhatsApp does not officially support. "
    "Numbers that send many unsolicited messages can be <b>restricted or banned</b>. Keep volume low "
    "(the default is 30/day with 45-120 s gaps), use warm-up on new numbers, only message businesses that "
    "are likely to want your offer, and honour every opt-out."
)

# status -> (label, semantic role)
STATUS_VIEW = {
    "logged_out": ("Not logged in", "neutral"),
    "starting": ("Starting...", "info"),
    "qr": ("Scan QR", "warning"),
    "connecting": ("Connecting...", "info"),
    "connected": ("Connected", "success"),
    "error": ("Needs attention", "danger"),
}
_FALLBACK = {  # (background, foreground) when the theme module is unavailable
    "neutral": ("#E8EAEE", "#4A5260"), "info": ("#E4EDFC", "#2F6FDB"), "warning": ("#FCEBDF", "#B8561F"),
    "success": ("#E2F4EB", "#1E9A61"), "danger": ("#FBE5E7", "#D63D4B"),
}
ERROR_TEXT = {
    "invalid_number": "That number is not on WhatsApp (or is malformed).",
    "not_connected": "WhatsApp is not connected - log in first.",
    "busy": "Another message is being sent - try again in a moment.",
    "not_confirmed": "Clicked send but could not confirm the message - check the chat.",
    "chat_open_timeout": "The chat did not open in time (slow connection?).",
    "send_button_missing": "Could not find the send button - WhatsApp may have changed its layout.",
    "empty_message": "Type a message first.",
    "timeout": "Timed out waiting for WhatsApp.",
    "page_crashed": "The WhatsApp page crashed; it is reloading.",
}


def _set_prop(w: QWidget, name: str, value: Any) -> None:
    w.setProperty(name, value)
    w.style().unpolish(w)
    w.style().polish(w)


class WhatsAppPanel(QWidget):
    statusChanged = Signal(str)

    def __init__(self, repo: Any = None, session: WhatsAppSession | None = None, parent: QWidget | None = None,
                 autostart: bool | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WhatsAppPanel")
        self.repo = repo
        self._own_session = session is None
        self.session = session or WhatsAppSession(self)
        self._sender: WhatsAppSender | None = None
        self._test_token = ""
        self._browser_forced: bool | None = None  # None = automatic
        self._logout_armed = False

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
        self.btn_login = QPushButton("Log in / Show QR")
        self.btn_login.setProperty("variant", "primary")
        self.btn_toggle = QPushButton("Hide browser")
        self.btn_toggle.setProperty("variant", "ghost")
        self.btn_use_here = QPushButton("Use here")
        self.btn_logout = QPushButton("Log out")
        self.btn_logout.setProperty("variant", "ghost")
        for b in (self.btn_login, self.btn_use_here, self.btn_toggle, self.btn_logout):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            head.addWidget(b)
        root.addLayout(head)

        self.detail = QLabel()
        self.detail.setProperty("role", "muted")
        self.detail.setWordWrap(True)
        root.addWidget(self.detail)

        # ---- one-time honest notice
        self.notice = QFrame()
        self.notice.setProperty("notice", "warning")
        nl = QHBoxLayout(self.notice)
        nl.setContentsMargins(12, 10, 12, 10)
        nt = QLabel(NOTICE_TEXT)
        nt.setWordWrap(True)
        nt.setTextFormat(Qt.TextFormat.RichText)
        self.btn_notice = QPushButton("Got it")
        self.btn_notice.setProperty("size", "sm")
        nl.addWidget(nt, 1)
        nl.addWidget(self.btn_notice, 0, Qt.AlignmentFlag.AlignTop)
        root.addWidget(self.notice)
        self.notice.setVisible(not self._notice_acked())

        # ---- embedded WhatsApp Web
        self.view = QWebEngineView()
        self.view.setPage(self.session.page)
        self.view.setMinimumHeight(560)
        self.view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        root.addWidget(self.view, 1)

        # ---- test message
        test = self._card()
        tl = QVBoxLayout(test)
        tl.setContentsMargins(16, 14, 16, 14)
        tl.setSpacing(8)
        h = QLabel("Send a test message")
        h.setProperty("role", "h3")
        tl.addWidget(h)
        row = QHBoxLayout()
        self.test_phone = QLineEdit()
        self.test_phone.setPlaceholderText("Number with country code, e.g. 91 98123 45678")
        self.test_text = QLineEdit("Test message from LeadGen")
        self.btn_test = QPushButton("Send test")
        row.addWidget(self.test_phone, 2)
        row.addWidget(self.test_text, 3)
        row.addWidget(self.btn_test)
        tl.addLayout(row)
        self.test_result = QLabel("Log in to enable test sends.")
        self.test_result.setProperty("role", "small")
        self.test_result.setWordWrap(True)
        tl.addWidget(self.test_result)
        root.addWidget(test)

        # ---- limits
        lim = self._card()
        ll = QVBoxLayout(lim)
        ll.setContentsMargins(16, 14, 16, 14)
        ll.setSpacing(8)
        h2 = QLabel("Sending limits")
        h2.setProperty("role", "h3")
        ll.addWidget(h2)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        self.sp_cap = self._spin(1, 1000, " / day")
        self.sp_min = self._spin(1, 3600, " s")
        self.sp_max = self._spin(1, 3600, " s")
        self.sp_qs = self._spin(0, 23, ":00")
        self.sp_qe = self._spin(0, 23, ":00")
        self.cb_warm = QCheckBox("Warm-up ramp (start low and add more each sending day)")
        self.sp_ws = self._spin(1, 1000, " on day 1")
        self.sp_step = self._spin(0, 1000, " more / day")
        self.sp_fail = self._spin(1, 50, " failures in a row")
        delay = QHBoxLayout()
        delay.addWidget(self.sp_min)
        delay.addWidget(QLabel("to"))
        delay.addWidget(self.sp_max)
        delay.addStretch(1)
        quiet = QHBoxLayout()
        quiet.addWidget(self.sp_qs)
        quiet.addWidget(QLabel("to"))
        quiet.addWidget(self.sp_qe)
        qhint = QLabel("(no sending in this window; same hour = off)")
        qhint.setProperty("role", "faint")
        quiet.addWidget(qhint)
        quiet.addStretch(1)
        warm = QHBoxLayout()
        warm.addWidget(self.sp_ws)
        warm.addWidget(self.sp_step)
        warm.addStretch(1)
        form.addRow("Daily cap", self.sp_cap)
        form.addRow("Random delay", delay)
        form.addRow("Quiet hours", quiet)
        form.addRow("", self.cb_warm)
        form.addRow("Warm-up", warm)
        form.addRow("Stop after", self.sp_fail)
        ll.addLayout(form)
        srow = QHBoxLayout()
        self.lim_msg = QLabel("")
        self.lim_msg.setProperty("role", "small")
        self.btn_save = QPushButton("Save limits")
        self.btn_save.setProperty("variant", "primary")
        srow.addWidget(self.lim_msg, 1)
        srow.addWidget(self.btn_save)
        ll.addLayout(srow)
        root.addWidget(lim)

        # ---- wiring
        self.btn_login.clicked.connect(self.login)
        self.btn_toggle.clicked.connect(self._toggle_browser)
        self.btn_use_here.clicked.connect(self.session.use_here)
        self.btn_logout.clicked.connect(self._logout_clicked)
        self.btn_notice.clicked.connect(self._ack_notice)
        self.btn_test.clicked.connect(self.send_test)
        self.test_phone.returnPressed.connect(self.send_test)
        self.btn_save.clicked.connect(self.save_limits)
        self.cb_warm.toggled.connect(self._sync_warm)
        self.session.statusChanged.connect(self._on_status)
        self.session.detailChanged.connect(self._on_detail)
        self.session.qrChanged.connect(lambda: self._show_browser(True))
        self.session.sendFinished.connect(self._on_send_finished)
        if _theme is not None:
            try:
                _theme.on_change(lambda *_: self._paint_pill(), self)
            except Exception:  # pragma: no cover - theme API drift must not break the panel
                pass

        self.load_limits()
        self._on_status(self.session.status)
        self._on_detail(self.session.detail)
        if autostart is None:
            autostart = self.session.has_saved_login()
        if autostart:
            self.session.start()

    # ------------------------------------------------------------------ building blocks
    @staticmethod
    def _card() -> QFrame:
        f = QFrame()
        f.setProperty("card", "true")
        if _theme is None:
            f.setFrameShape(QFrame.Shape.StyledPanel)
        return f

    @staticmethod
    def _spin(lo: int, hi: int, suffix: str) -> QSpinBox:
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setSuffix(suffix)
        s.setMinimumWidth(110)
        return s

    def sender(self) -> WhatsAppSender:
        """Shared send_fn adapter for OutreachRunner (create on the GUI thread; call from any thread)."""
        if self._sender is None:
            self._sender = WhatsAppSender(self.session, parent=self)
        return self._sender

    # ------------------------------------------------------------------ status
    def _pill_colors(self, role: str) -> tuple[str, str]:
        if _theme is not None:
            try:
                return _theme.hex_(_theme.soft_role(role)), _theme.hex_(_theme.fg_role(role))
            except Exception:  # pragma: no cover
                pass
        return _FALLBACK.get(role, _FALLBACK["neutral"])

    def _paint_pill(self) -> None:
        text, role = STATUS_VIEW.get(self.session.status, ("Unknown", "neutral"))
        if self.session.status == "connected" and self.session.me:
            text = f"Connected as {display_phone(self.session.me, self._cc())}"
        bg, fg = self._pill_colors(role)
        self.pill.setText(f"●  {text}")
        self.pill.setStyleSheet(f"QLabel#WaStatusPill {{ background: {bg}; color: {fg}; border-radius: 11px; "
                                f"padding: 3px 10px; font-size: 12px; font-weight: 600; }}")

    def pill_text(self) -> str:
        return self.pill.text().replace("●", "").strip()

    def _on_status(self, status: str) -> None:
        self._paint_pill()
        connected = status == "connected"
        self.btn_test.setEnabled(connected and not self._test_token)
        if not self._test_token:
            self.test_result.setText("Ready." if connected else "Log in to enable test sends.")
        self.btn_logout.setEnabled(status in ("connected", "qr", "connecting", "error"))
        self.btn_login.setText("Reload" if status == "error" else "Log in / Show QR")
        self.btn_login.setVisible(status in ("logged_out", "error"))
        self.btn_use_here.setVisible(status == "error" and "another window" in (self.session.detail or ""))
        if self._browser_forced is None:
            self._apply_browser(status in ("qr", "error", "starting", "connecting"))
        self.statusChanged.emit(status)

    def _on_detail(self, detail: str) -> None:
        self.detail.setText(detail or "")
        self.detail.setVisible(bool(detail))
        self.btn_use_here.setVisible(self.session.status == "error" and "another window" in (detail or ""))
        self._paint_pill()

    def _apply_browser(self, show: bool) -> None:
        self.view.setVisible(show)
        self.btn_toggle.setText("Hide browser" if show else "Show browser")

    def _show_browser(self, show: bool) -> None:
        self._browser_forced = None if show else False
        self._apply_browser(show)

    def _toggle_browser(self) -> None:
        show = not self.view.isVisible()
        self._browser_forced = show
        self._apply_browser(show)

    def login(self) -> None:
        self._browser_forced = None
        self._apply_browser(True)
        self.session.start()

    def _logout_clicked(self) -> None:
        if not self._logout_armed:  # inline two-step confirm instead of a modal box
            self._logout_armed = True
            self.btn_logout.setText("Click again to log out")
            _set_prop(self.btn_logout, "variant", "danger")
            QTimer.singleShot(4000, self._disarm_logout)
            return
        self._disarm_logout()
        self._browser_forced = None
        self.session.logout()

    def _disarm_logout(self) -> None:
        self._logout_armed = False
        self.btn_logout.setText("Log out")
        _set_prop(self.btn_logout, "variant", "ghost")

    # ------------------------------------------------------------------ notice
    def _notice_acked(self) -> bool:
        return bool(self.repo is not None and self.repo.get_setting(NOTICE_KEY) == "1")

    def _ack_notice(self) -> None:
        if self.repo is not None:
            self.repo.set_setting(NOTICE_KEY, "1")
        self.notice.hide()

    # ------------------------------------------------------------------ test send
    def _cc(self) -> str:
        if self.repo is not None:
            return self.repo.get_setting("default_country_code", "91") or "91"
        return "91"

    def send_test(self) -> None:
        if self._test_token:
            return
        if not self.session.is_connected():
            self.test_result.setText(ERROR_TEXT["not_connected"])
            return
        phone = normalize_phone(self.test_phone.text(), self._cc())
        if not phone:
            self.test_result.setText("Enter a valid phone number (with country code if outside the default).")
            return
        text = self.test_text.text().strip()
        if not text:
            self.test_result.setText(ERROR_TEXT["empty_message"])
            return
        self._test_token = f"test-{uuid.uuid4().hex[:8]}"
        self.btn_test.setEnabled(False)
        self.test_result.setText(f"Sending to {display_phone(phone, self._cc())}...")
        self.session.send_message(self._test_token, phone, text)

    def _on_send_finished(self, token: str, ok: bool, error: str) -> None:
        if token != self._test_token:
            return
        self._test_token = ""
        self.btn_test.setEnabled(self.session.is_connected())
        if ok:
            self.test_result.setText("Sent. Check the chat on your phone." if not error else
                                     "Queued in WhatsApp (clock icon) - it goes out when your phone is online.")
        else:
            self.test_result.setText("Not sent: " + ERROR_TEXT.get(error, error or "unknown error"))

    # ------------------------------------------------------------------ limits
    def load_limits(self) -> Limits:
        lm = Limits.load(self.repo, CHANNEL) if self.repo is not None else Limits.defaults(CHANNEL)
        self.sp_cap.setValue(lm.daily_cap)
        self.sp_min.setValue(int(lm.min_delay_s))
        self.sp_max.setValue(int(lm.max_delay_s))
        self.sp_qs.setValue(lm.quiet_start)
        self.sp_qe.setValue(lm.quiet_end)
        self.cb_warm.setChecked(lm.warmup)
        self.sp_ws.setValue(lm.warmup_start)
        self.sp_step.setValue(lm.warmup_step)
        self.sp_fail.setValue(lm.stop_after_consecutive_failures)
        self._sync_warm(lm.warmup)
        return lm

    def limits(self) -> Limits:
        return Limits(daily_cap=self.sp_cap.value(), min_delay_s=float(self.sp_min.value()),
                      max_delay_s=float(self.sp_max.value()), quiet_start=self.sp_qs.value(),
                      quiet_end=self.sp_qe.value(), warmup=self.cb_warm.isChecked(),
                      warmup_start=self.sp_ws.value(), warmup_step=self.sp_step.value(),
                      stop_after_consecutive_failures=self.sp_fail.value()).normalized()

    def save_limits(self) -> Limits:
        lm = self.limits()
        note = ""
        if self.sp_max.value() < self.sp_min.value():
            self.sp_max.setValue(self.sp_min.value())
            note = " Max delay raised to match the minimum."
        if self.repo is not None:
            lm.save(self.repo, CHANNEL)
        self.lim_msg.setText("Saved." + note)
        return lm

    def _sync_warm(self, on: bool) -> None:
        self.sp_ws.setEnabled(bool(on))
        self.sp_step.setEnabled(bool(on))

    # ------------------------------------------------------------------ teardown
    def shutdown(self) -> None:
        """Call on app exit when the panel created its own session."""
        self.view.setPage(None)
        if self._own_session:
            self.session.shutdown()
