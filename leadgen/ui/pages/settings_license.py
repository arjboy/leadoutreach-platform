"""Settings > License: plan, status, dates, transfers, the usage-data switch, sign out / deregister.

Like the activation page it never imports the licensing package: ``ctx.license_backend`` (set by the release-channel
startup code in ui/app.py) supplies ``info()``, ``sign_out()`` and ``deregister()``. No backend = the dev channel.
Backend calls run on a worker thread; afterwards ``ctx.request_relock`` puts the in-app activation page back
in place of every app page (no restart)."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QWidget

from ... import branding
from .. import icons, theme
from ..widgets import Card, ConfirmDialog, button, divider, label
from ..widgets.usage_toggle import UsageSharingToggle
from .activation import ERROR_TEXT, ActionResult, LicenseInfo, _Spinner
from .settings import Section

DEV_MESSAGE = "Development build — license not required"

SIGN_OUT_TITLE = "Sign out on this computer?"
SIGN_OUT_BODY = ("This removes the license from this PC. The key stays tied to this PC, so you can sign in again "
                 "here whenever you like. Your leads and data are untouched.")
DEREG_TITLE = "Deregister this computer?"


def dereg_body(left: int | None) -> str:
    n = "one of your transfers" if left is None else f"one transfer (you have {left} left)"
    return ("This releases the key so it can be activated on another PC. It uses " + n + " and keeps the original "
            "expiry date. This PC will stop working until you activate a key again. Your leads and data are "
            "untouched.")


def fmt_date(ts: float | None, with_time: bool = False) -> str:
    if ts is None:
        return ""
    d = datetime.fromtimestamp(ts)
    return d.strftime("%d %b %Y, %H:%M") if with_time else d.strftime("%d %b %Y")


def action_error(code: str, message: str = "") -> str:
    texts = {
        "no_transfers_left": "This license has no transfers left, so it can't be moved. Please contact support.",
        "network": "Couldn't reach the license server. Check your internet connection and try again. "
                   "Nothing was changed.",
        "revoked": "This license was revoked, so it can't be moved to another computer. Please contact support.",
        "expired": "This license has expired, so it can't be moved to another computer.",
    }
    return texts.get(code) or ERROR_TEXT.get(code) or message or "That didn't work. Nothing was changed."


class LicenseSection(Section):
    def __init__(self, ctx) -> None:
        super().__init__("License", "Your plan, this computer, and privacy of usage data.")
        self.ctx = ctx
        self.backend = getattr(ctx, "license_backend", None)
        self.info: LicenseInfo | None = None
        self._busy = False
        self._err_role = "danger"

        if self.backend is None:                     # dev channel: nothing to manage
            card = Card(padding=20)
            self.dev_label = label(DEV_MESSAGE, "h3")
            card.add(self.dev_label)
            self.lay.addWidget(card)
            self.finish()
            return

        card = Card(padding=20, spacing=12)
        self.plan_label = label("", "h2", wrap=True)
        card.add(self.plan_label)
        self.status_label = label("", "muted", wrap=True)
        card.add(self.status_label)
        card.add(divider())
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        self.values: dict[str, object] = {}
        for i, (key, title) in enumerate((("activated", "Activated"), ("expires", "Expires"),
                                          ("checked", "Last license check"), ("transfers", "Transfers left"))):
            grid.addWidget(label(title, "caption"), i, 0)
            v = label("", None, wrap=True)
            grid.addWidget(v, i, 1)
            self.values[key] = v
        card.add(grid)
        self.lay.addWidget(card)

        priv = Card("Usage data", padding=20, spacing=8)
        self.usage = UsageSharingToggle(ctx)          # the same single setting as Settings > General > Privacy
        priv.add(self.usage)
        self.lay.addWidget(priv)

        acts = Card("This computer", padding=20, spacing=12)
        self.sign_out_btn = button("Sign out on this computer", "lock")
        self.sign_out_btn.clicked.connect(self.sign_out)
        acts.add(self._left(self.sign_out_btn))
        acts.add(label("Removes the license from this PC. The key stays tied to this PC, so you can sign in again "
                       "here.", "small", wrap=True))
        acts.add(divider())
        self.dereg_btn = button("Deregister this computer", "refresh")
        self.dereg_btn.clicked.connect(self.deregister)
        acts.add(self._left(self.dereg_btn))
        self.dereg_hint = label("", "small", wrap=True)
        acts.add(self.dereg_hint)

        self.notice = QFrame()
        self.notice.setProperty("notice", "danger")
        nl = QHBoxLayout(self.notice)
        nl.setContentsMargins(14, 10, 14, 10)
        nl.setSpacing(10)
        self.notice_icon = label("")
        self.notice_icon.setFixedSize(18, 18)
        nl.addWidget(self.notice_icon)
        self.notice_text = label("", None, wrap=True)
        nl.addWidget(self.notice_text, 1)
        self.notice.hide()
        acts.add(self.notice)

        busy = QHBoxLayout()
        busy.setSpacing(8)
        self.spinner = _Spinner(16)
        self.spinner.hide()
        busy.addWidget(self.spinner)
        self.busy_label = label("", "muted")
        busy.addWidget(self.busy_label, 1)
        self.busy_row = QWidget()
        self.busy_row.setLayout(busy)
        self.busy_row.hide()
        acts.add(self.busy_row)
        self.lay.addWidget(acts)
        self.finish()
        theme.on_change(lambda *_: self._paint_notice(), self)
        self.refresh()

    @staticmethod
    def _left(btn) -> QWidget:
        w = QWidget()
        r = QHBoxLayout(w)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(btn)
        r.addStretch(1)
        return w

    # ---- display ----------------------------------------------------------------
    def refresh(self) -> None:
        if self.backend is None:
            return
        try:
            self.info = self.backend.info()
        except Exception:  # noqa: BLE001 - never break Settings because the license file is unreadable
            self.info = LicenseInfo(valid=False, summary="License status unavailable", status_text="Unavailable")
        self._render()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if self.backend is not None and not self._busy:
            self.refresh()

    def _render(self) -> None:
        i = self.info
        self.plan_label.setText(i.summary or "No license")
        self.status_label.setText("Status: " + (i.status_text or ("Active" if i.valid else "Not active")))
        self.values["activated"].setText(fmt_date(i.activated_at) or "Not available")
        self.values["expires"].setText("Lifetime" if i.lifetime else (fmt_date(i.expires_at) or "Not available"))
        self.values["checked"].setText(fmt_date(i.last_check, True) or "Not checked yet")
        self.values["transfers"].setText("Not known yet" if i.transfers_left is None else str(i.transfers_left))
        self._sync()

    def dereg_block_reason(self) -> str:
        i = self.info
        if i is None:
            return ""
        if i.transfers_left is not None and i.transfers_left <= 0:
            return "No transfers left on this license, so it can't be moved. Contact support if you need to move it."
        if i.offline:
            return "You appear to be offline. Connect to the internet to deregister this computer."
        return ""

    def _sync(self) -> None:
        reason = self.dereg_block_reason()
        self.sign_out_btn.setEnabled(not self._busy)
        self.dereg_btn.setEnabled(not self._busy and not reason)
        if reason:
            self.dereg_hint.setText(reason)
        else:
            self.dereg_hint.setText("Releases the key so it can be activated on another PC. Uses one transfer and "
                                    "keeps the original expiry.")

    def _paint_notice(self) -> None:
        if hasattr(self, "notice_icon"):
            self.notice_icon.setPixmap(icons.pixmap("alert", self._err_role, 18))

    def _show_error(self, text: str, role: str = "danger") -> None:
        self._err_role = role
        self.notice.setProperty("notice", role)
        self.notice.style().unpolish(self.notice)
        self.notice.style().polish(self.notice)
        self.notice_text.setText(text)
        self._paint_notice()
        self.notice.show()

    # ---- actions ----------------------------------------------------------------
    def _ask(self, title: str, body: str, confirm: str, danger: bool) -> bool:
        return ConfirmDialog.ask(self.window(), title, body, confirm, danger=danger, icon="alert" if danger else "info")

    def _begin(self, text: str) -> None:
        self._busy = True
        self.notice.hide()
        self.busy_label.setText(text)
        self.busy_row.show()
        self.spinner.show()
        self.spinner.start()
        self._sync()

    def _end(self) -> None:
        self._busy = False
        self.spinner.stop()
        self.busy_row.hide()
        self._sync()

    def sign_out(self) -> None:
        if self._busy or not self._ask(SIGN_OUT_TITLE, SIGN_OUT_BODY, "Sign out", False):
            return
        self._run(self.backend.sign_out, "Signing out…")

    def deregister(self) -> None:
        if self._busy or self.dereg_block_reason():
            return
        left = self.info.transfers_left if self.info else None
        if not self._ask(DEREG_TITLE, dereg_body(left), "Deregister", True):
            return
        self._run(self.backend.deregister, "Releasing this license…")

    def _run(self, fn, busy_text: str) -> None:
        self._begin(busy_text)
        self.ctx.run(fn, on_result=self._done,
                     on_error=lambda m: self._done(ActionResult(False, "server_error", m)))

    def _done(self, r: ActionResult) -> None:
        self._end()
        if not r.ok:
            self._show_error(action_error(r.code, r.message), "warning" if r.code == "network" else "danger")
            self.refresh()
            return
        relock = getattr(self.ctx, "request_relock", None)
        if relock is not None:
            relock("not_activated", "")
        else:                                    # no app shell (tests / embedded): just show the new state
            self.refresh()
