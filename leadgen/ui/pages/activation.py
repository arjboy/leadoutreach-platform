"""License activation page: the first step of the first-run wizard, and the full-window lock screen when a set-up
copy has no valid license. It never imports the licensing package (only leadgen/ui/app.py may): the caller passes a
backend with ``validate(text) -> bool``, ``activate(key, share) -> ActivationResult`` and ``recheck()``."""
from __future__ import annotations

import re
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ... import branding
from .. import icons, theme
from ..widgets import button, label, set_prop
from ..widgets.sidebar import Wordmark
from ..widgets.usage_toggle import UsageSharingToggle

KEY_CHARS = 24                     # LOUT (or older LGEN) + 4 groups of 4 + 4 checksum characters
SUCCESS_DELAY_MS = 1400

ERROR_TEXT = {
    "bad_key_format": "That license key isn't valid. Check it for typos, or contact support.",
    "key_not_found": "That license key isn't valid. Check it for typos, or contact support.",
    "key_already_used": "This key is already in use on another computer. Each key works on one computer only.",
    "revoked": "This license was revoked. Please contact support.",
    "expired": "This license has expired. Enter a new key to keep going.",
    "machine_mismatch": "This license belongs to a different computer. Contact support to move it.",
    "no_transfers_left": "This license has used all of its computer transfers. Please contact support.",
    "rate_limited": "Too many attempts. Wait a few minutes, then try again.",
    "network": "Couldn't reach the license server. Check your internet connection and try again.",
    "server_error": "The license server had a problem. Please try again in a little while.",
    "clock_tampered": "Your computer's clock looks wrong. Fix the date and time, then try again.",
    "offline_expired": "Couldn't reach the license server. Connect to the internet and try again.",
    "not_activated": "Enter your license key to begin.",
    "tampered": "The saved license is damaged. Enter your key again to repair it.",
    "bad_token": "The license data wasn't valid. Enter your key again.",
    "bad_request": "The license server didn't understand the request. Please update the app and try again.",
    "integrity": "The app's files were modified. Please reinstall the app.",
    "update_required": f"This version of {branding.APP_NAME} is no longer supported — please update to activate a license.",
    "unavailable": "The license check isn't available in this copy. Please reinstall the app.",
}
RETRY_CODES = {"network", "server_error", "offline_expired", "rate_limited"}
SOFT_CODES = {"network", "offline_expired", "clock_tampered", "server_error", "rate_limited"}   # shown as a warning
BLOCKED_CODES = {"integrity", "unavailable"}         # entering a key cannot fix these
BANNER_TEXT = {
    "expired": "Your license has expired",
    "revoked": "This license was revoked",
    "network": "Couldn't reach the license server — connect to the internet",
    "offline_expired": "Couldn't reach the license server — connect to the internet",
    "clock_tampered": "Your computer's clock looks wrong",
    "machine_mismatch": "This license belongs to a different computer",
    "tampered": "The saved license is damaged",
    "integrity": "The app's files were modified",
    "unavailable": "The license check isn't available",
}
WARN_BANNERS = {"network", "offline_expired", "clock_tampered", "tampered"}
PRIVACY_LINE = ("Activation sends your key and a scrambled hardware fingerprint to the license server. "
                "Your leads, messages and contacts never leave this computer.")


@dataclass
class ActivationResult:
    ok: bool
    code: str = "ok"
    message: str = ""
    plan: str | None = None
    days_left: float | None = None      # None with ok => lifetime


@dataclass
class LicenseInfo:
    """What Settings > License shows. ``summary``/``remaining`` come from the licensing client so the wording (days,
    hours under 24 h for custom plans) lives in one place."""
    valid: bool = False
    plan: str = ""
    summary: str = ""              # "Custom license, 3 days left" / "Lifetime license" / the reason when not valid
    status_text: str = ""          # "Active" or the plain-language reason
    lifetime: bool = False
    activated_at: float | None = None
    expires_at: float | None = None
    last_check: float | None = None
    transfers_left: int | None = None      # None = not known yet
    offline: bool = False                  # the last online check is overdue (probably offline)


@dataclass
class ActionResult:
    ok: bool
    code: str = "ok"
    message: str = ""
    transfers_left: int | None = None


def format_key(raw: str) -> str:
    """Whatever was typed or pasted (any case, spaces, newlines, dashes) -> LGEN-XXXX-XXXX-XXXX-XXXX-XXXX (partial ok)."""
    s = re.sub(r"[^A-Za-z0-9]", "", raw or "").upper()
    if len(s) == KEY_CHARS - 4 and not s.startswith("LGEN"):      # pasted without the LGEN prefix
        s = "LGEN" + s
    s = s[:KEY_CHARS]
    return "-".join(s[i:i + 4] for i in range(0, len(s), 4))


def success_text(r: ActivationResult) -> str:
    if r.days_left is None:
        return "You're all set — lifetime license."
    d = int(r.days_left)
    plan = (r.plan or "").capitalize()
    return f"You're all set — {plan + ' plan, ' if plan else ''}{d} day{'s' if d != 1 else ''} left."


class _Spinner(QWidget):
    def __init__(self, size: int = 16) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self._a = 0
        self._t = QTimer(self)
        self._t.setInterval(40)
        self._t.timeout.connect(self._tick)
        theme.on_change(lambda *_: self.update(), self)

    def start(self) -> None:
        self._t.start()

    def stop(self) -> None:
        self._t.stop()

    def _tick(self) -> None:
        self._a = (self._a + 30) % 360
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(2, 2, self.width() - 4, self.height() - 4)
        p.setPen(QPen(theme.c("border_strong"), 2))
        p.drawEllipse(r)
        pen = QPen(theme.c("accent"), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(r, -self._a * 16, 90 * 16)
        p.end()


class KeyEdit(QLineEdit):
    """Auto-uppercasing, auto-dashing key field that accepts messy pastes."""

    def __init__(self) -> None:
        super().__init__()
        self.setMaxLength(96)
        self.setPlaceholderText("LOUT-XXXX-XXXX-XXXX-XXXX-XXXX")
        f = QFont("Consolas")
        f.setStyleHint(QFont.StyleHint.Monospace)
        f.setPixelSize(16)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.0)
        self.setFont(f)
        self.setMinimumHeight(46)
        self.setAccessibleName("License key")
        self._fixing = False
        self.textChanged.connect(self._reformat)      # typing, pasting and programmatic setText all normalise

    def _reformat(self, text: str) -> None:
        out = format_key(text)
        if out == text or self._fixing:
            return
        n = sum(ch.isalnum() for ch in text[:self.cursorPosition()])
        self._fixing = True
        try:
            self.setText(out)
        finally:
            self._fixing = False
        pos, seen = 0, 0
        if n:
            pos = len(out)
            for i, ch in enumerate(out):
                if ch.isalnum():
                    seen += 1
                if seen == n:
                    pos = i + 1
                    break
        self.setCursorPosition(pos)


class ActivationPage(QWidget):
    activated = Signal(object)          # ActivationResult, after the short "all set" moment
    quitRequested = Signal()

    def __init__(self, ctx, backend, reason_code: str | None = None, reason_text: str = "",
                 embedded: bool = False) -> None:
        super().__init__()
        self.ctx, self.backend, self.embedded = ctx, backend, embedded
        self.reason_code = reason_code if reason_code not in (None, "not_activated") else None
        self.setObjectName("ActivationPage")
        self._busy = False
        self._done = False
        self._token = 0
        self._status_role: str | None = None
        self.blocked = self.reason_code in BLOCKED_CODES

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)
        self.card = QFrame()
        self.card.setMaximumWidth(560 if embedded else 520)
        if not embedded:
            self.card.setProperty("card", True)
        lay = QVBoxLayout(self.card)
        m = 0 if embedded else 32
        lay.setContentsMargins(m, m, m, m)
        lay.setSpacing(12)

        self.brand = QWidget()
        bl = QHBoxLayout(self.brand)
        bl.setContentsMargins(0, 0, 0, 4)
        bl.setSpacing(10)
        self.name_label = Wordmark(34)            # the logo already reads the product name
        bl.addWidget(self.name_label)
        bl.addStretch(1)
        self.brand.setVisible(not embedded)       # the wizard's side panel already shows the logo
        lay.addWidget(self.brand)

        self.banner = QFrame()
        bn = QHBoxLayout(self.banner)
        bn.setContentsMargins(14, 10, 12, 10)
        bn.setSpacing(10)
        self.banner_icon = label("")
        self.banner_icon.setFixedSize(18, 18)
        bn.addWidget(self.banner_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.banner_text = label("", "h3", wrap=True)
        bn.addWidget(self.banner_text, 1)
        self.banner_retry = button("Check again", None, None, "sm")
        self.banner_retry.clicked.connect(self.retry)
        self.banner_retry.hide()
        bn.addWidget(self.banner_retry, 0, Qt.AlignmentFlag.AlignVCenter)
        self.banner.hide()
        lay.addWidget(self.banner)
        lay.addSpacing(6)

        self.heading = label(f"Activate {branding.APP_NAME}", "display", wrap=True)
        lay.addWidget(self.heading)
        self.subtitle = label("Enter the license key from your purchase email to get started. It only takes a "
                              "moment.", "muted", wrap=True)
        lay.addWidget(self.subtitle)
        lay.addSpacing(6)

        self.form = QWidget()
        fl = QVBoxLayout(self.form)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(8)
        fl.addWidget(label("License key", "caption"))
        self.key = KeyEdit()
        self.key.textChanged.connect(self._on_key_changed)
        self.key.returnPressed.connect(self.submit)
        fl.addWidget(self.key)
        status = QHBoxLayout()
        status.setContentsMargins(0, 0, 0, 0)
        status.setSpacing(8)
        self.spinner = _Spinner(16)
        self.spinner.hide()
        status.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignTop)
        self.status_icon = label("")
        self.status_icon.setFixedSize(16, 16)
        self.status_icon.hide()
        status.addWidget(self.status_icon, 0, Qt.AlignmentFlag.AlignTop)
        self.status = label("", None, wrap=True)
        self.status.setAccessibleName("Activation status")
        status.addWidget(self.status, 1)
        self.retry_btn = button("Retry", "refresh", "link", "sm")
        self.retry_btn.clicked.connect(self.retry)
        self.retry_btn.hide()
        status.addWidget(self.retry_btn, 0, Qt.AlignmentFlag.AlignTop)
        self.status_row = QWidget()
        self.status_row.setLayout(status)
        self.status_row.setMinimumHeight(20)
        fl.addWidget(self.status_row)
        self.usage = UsageSharingToggle(ctx)
        fl.addWidget(self.usage)
        fl.addSpacing(6)
        self.activate_btn = button("Activate", None, "primary", "lg")
        self.activate_btn.setMinimumHeight(44)
        self.activate_btn.setAccessibleName(f"Activate {branding.APP_NAME}")
        self.activate_btn.setDefault(True)
        self.activate_btn.clicked.connect(self.submit)
        fl.addWidget(self.activate_btn)
        lay.addWidget(self.form)

        lay.addSpacing(4)
        self.privacy = label(PRIVACY_LINE, "faint", wrap=True)
        lay.addWidget(self.privacy)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        support = "Need a key? Contact support."
        if branding.SUPPORT_EMAIL:
            support = f"Need a key? Contact support: {branding.SUPPORT_EMAIL}"
        self.support = label(support, "faint", wrap=True, selectable=True)
        foot.addWidget(self.support, 1)
        self.quit_btn = button("Quit", None, "link", "sm")
        self.quit_btn.setAccessibleName(f"Quit {branding.APP_NAME}")
        self.quit_btn.clicked.connect(self.quitRequested.emit)
        foot.addWidget(self.quit_btn, 0, Qt.AlignmentFlag.AlignRight)
        lay.addLayout(foot)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        if embedded:
            row.addWidget(self.card, 1)
            row.addStretch(0)
        else:
            row.addStretch(1)
            row.addWidget(self.card, 100)
            row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)

        self.setTabOrder(self.key, self.usage.box)
        self.setTabOrder(self.usage.box, self.activate_btn)
        self.setTabOrder(self.activate_btn, self.quit_btn)
        theme.on_change(lambda *_: self._restyle(), self)
        self._apply_reason(reason_text if self.reason_code else "")
        self._restyle()
        self._sync()

    # ---- state ------------------------------------------------------------------
    def key_state(self) -> str:
        n = len(re.sub(r"[^A-Z0-9]", "", self.key.text()))
        if n == 0:
            return "empty"
        if n < KEY_CHARS:
            return "partial"
        return "complete"

    def _restyle(self) -> None:
        p = theme.palette()
        self.key.setStyleSheet("")   # deliberately no valid/invalid colouring: it would leak which guesses are well-formed
        self._paint_icons()

    def _paint_icons(self) -> None:
        self.banner_icon.setPixmap(icons.pixmap("alert", "warning" if self.reason_code in WARN_BANNERS else "danger",
                                                18))
        if self._status_role:
            self.status_icon.setPixmap(icons.pixmap("check-circle" if self._status_role == "success" else "alert",
                                                    self._status_role, 16))

    def _set_status(self, text: str = "", role: str | None = None, retry: bool = False, busy: bool = False) -> None:
        self._status_role = role
        self.status.setText(text)
        self.status.setAccessibleName(text or "Activation status")  # UIA / screen readers read the actual message
        self.status.setStyleSheet(f"color: {theme.hex_(role)};" if role else "")
        self.status_icon.setVisible(bool(role) and not busy)
        self.retry_btn.setVisible(retry)
        self.spinner.setVisible(busy)
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()
        self._paint_icons()

    def _apply_reason(self, reason_text: str) -> None:
        code = self.reason_code
        if not code and not reason_text:
            return
        set_prop(self.banner, "notice", "warning" if code in WARN_BANNERS else "danger")
        self.banner_text.setText(BANNER_TEXT.get(code or "", reason_text or "This copy needs to be activated"))
        self.banner_retry.setVisible(code in ("network", "offline_expired", "clock_tampered"))
        self.banner.show()
        if self.blocked:
            self.form.hide()
            self.privacy.hide()
            self.heading.setText("This copy can't start")
            self.subtitle.setText(ERROR_TEXT.get(code, reason_text))
            self.support.setText("Need help? Contact support.")
        elif code in ("network", "offline_expired"):
            self.subtitle.setText(f"Your license is saved on this computer. {branding.APP_NAME} just needs to check "
                                  "it online once.")
        elif code == "clock_tampered":
            self.subtitle.setText("Fix the date and time on this computer, connect to the internet, then check again.")

    def _sync(self) -> None:
        st = self.key_state()
        self.activate_btn.setEnabled(st == "complete" and not self._busy and not self._done and not self.blocked
                                     and self._lock_left() <= 0)
        self.key.setReadOnly(self._busy or self._done)
        self.usage.setEnabled(not self._busy and not self._done)

    def _on_key_changed(self, _t: str = "") -> None:
        if self._done or self._busy:
            return
        if self._lock_left() <= 0:
            self._set_status("")
        self._sync()

    # ---- actions ------------------------------------------------------------------
    def submit(self) -> None:
        if self._busy or self._done or self.blocked or self.key_state() != "complete" or self._lock_left() > 0:
            return
        self._start(self.backend.activate, self.key.text(), self.usage.box.isChecked())

    def retry(self) -> None:
        if self._busy or self._done or self.blocked:
            return
        if self.key_state() == "complete":
            self.submit()
        else:
            self._start(self.backend.recheck)

    def _start(self, fn, *args) -> None:
        self._busy = True
        self._token += 1
        tok = self._token
        self.activate_btn.setText("Activating…")
        self.banner_retry.setEnabled(False)
        self._set_status("Contacting the license server…", None, busy=True)
        self._sync()
        self.ctx.run(fn, *args, on_result=lambda r: self._finished(tok, r),
                     on_error=lambda m: self._finished(tok, ActivationResult(False, "server_error", str(m))))

    def _finished(self, tok: int, r) -> None:
        if tok != self._token:
            return
        self._busy = False
        self.activate_btn.setText("Activate")
        self.banner_retry.setEnabled(True)
        if r.ok:
            self._put("activation.fails", 0)
            self._put("activation.lock_until", 0)
            self._done = True
            self.activate_btn.setText("Continuing…")
            self._set_status(success_text(r), "success")
            self._sync()
            QTimer.singleShot(SUCCESS_DELAY_MS, lambda: self.activated.emit(r))
            return
        if r.code in ("bad_key_format", "key_not_found"):
            self._note_failure()
        self.show_error(r.code, r.message)
        if self._lock_left() > 0:
            self._show_lock()
        self._sync()

    # ---- local brute-force throttle: 5 wrong keys -> 30 s, doubling up to 15 min (survives restarts) -------------------
    FAIL_LIMIT = 5

    def _get(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.ctx.setting(key, "") or default)
        except (AttributeError, TypeError, ValueError):
            return default

    def _put(self, key: str, value) -> None:
        try:
            self.ctx.set_setting(key, str(value))
        except AttributeError:
            pass

    def _lock_left(self) -> float:
        import time
        return max(0.0, self._get("activation.lock_until") - time.time())

    def _note_failure(self) -> None:
        import time
        n = int(self._get("activation.fails")) + 1
        self._put("activation.fails", n)
        if n >= self.FAIL_LIMIT:
            self._put("activation.lock_until", time.time() + min(900, 30 * 2 ** (n - self.FAIL_LIMIT)))

    def _show_lock(self) -> None:
        left = int(self._lock_left() + 0.999)
        self._set_status(f"Too many attempts. Try again in {left // 60}:{left % 60:02d}.", "warning")
        if not getattr(self, "_lock_timer", None):
            self._lock_timer = QTimer(self)
            self._lock_timer.timeout.connect(self._tick_lock)
        self._lock_timer.start(1000)

    def _tick_lock(self) -> None:
        if self._lock_left() > 0:
            left = int(self._lock_left() + 0.999)
            self._set_status(f"Too many attempts. Try again in {left // 60}:{left % 60:02d}.", "warning")
        else:
            self._lock_timer.stop()
            self._set_status("")
        self._sync()

    def show_error(self, code: str, message: str = "") -> None:
        text = ERROR_TEXT.get(code) or message or "Activation didn't work. Please try again."
        self._set_status(text, "warning" if code in SOFT_CODES else "danger", retry=code in RETRY_CODES)

    def focus_key(self) -> None:
        if not self.blocked:
            self.key.setFocus()

    def keyPressEvent(self, e) -> None:  # noqa: N802 - Esc must never close or quit anything
        if e.key() == Qt.Key.Key_Escape:
            e.accept()
            return
        super().keyPressEvent(e)
