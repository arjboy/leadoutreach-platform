"""Pre-flight check shown before EVERY manual run (and used to resume a paused one). Nothing is sent until the user
presses 'Start sending'. Shows: which accounts will send (status, today's cap left), how many messages, how long it
will take, the first three merged messages, what will be skipped, and every warning."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QSpinBox, QVBoxLayout, QWidget

from ...services.preflight import Preflight
from .. import runtime
from .badge import Badge
from .base import button, label, set_prop
from .dialogs import StyledDialog
from .runner_strip import CapBar

CHANNEL_NAME = {"whatsapp": "WhatsApp", "email": "Email"}


def _status_role(u: dict[str, Any]) -> str:
    if u["capped"]:
        return "danger"
    if not u["usable"]:
        return "warning"
    return "success" if u["status"] in ("connected", "ok") else "info"


class _MessageCard(QFrame):
    def __init__(self, m: dict[str, Any], channel: str) -> None:
        super().__init__()
        set_prop(self, "card", "flat")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(3)
        lay.addWidget(label(f"{m['lead']}  ·  {m['to']}  ·  via {m['account']}", "small"))
        if channel == "email" and m.get("subject"):
            lay.addWidget(label(m["subject"], "h3", wrap=True))
        body = " ".join((m.get("body") or "").split())
        if len(body) > 200:
            body = body[:197].rstrip() + "…"
        lb = label(body, None, wrap=True)
        lb.setMinimumHeight(40 if len(body) > 80 else 20)
        lay.addWidget(lb)


class PreflightDialog(StyledDialog):
    computed = Signal(object)            # test hook: the latest Preflight

    def __init__(self, ctx, channel: str, n: int | None = None, accounts: list[str] | None = None,
                 rotate: bool | None = None, campaign_id: int | None = None, resume: bool = False,
                 parent: QWidget | None = None, limits: Any = None) -> None:
        super().__init__(parent or getattr(ctx, "window", None),
                         "Resume sending?" if resume else "Ready to send?",
                         f"Check this before LeadOutreach starts messaging real people on {CHANNEL_NAME[channel]}. "
                         "Nothing is sent until you press Start.", "send", width=720)
        self.ctx, self.channel = ctx, channel
        self.rt = runtime.of(ctx)
        self.campaign_id = campaign_id
        self.limits = limits
        self.pf: Preflight | None = None
        self.params: dict[str, Any] | None = None
        self._token = 0
        self._busy_start = False
        accs = self.rt.accounts(channel)
        self._selected = set(accounts) if accounts else (
            {a.id for a in accs} if (rotate if rotate is not None else self.rt.rotate_enabled(channel))
            else {next((a.id for a in accs if a.active), accs[0].id)} if accs else set())
        self._n_default = n if n is not None else 0

        # ---- how many
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(label("Send next", "h3"))
        self.spin = QSpinBox()
        self.spin.setRange(0, 100000)
        self.spin.setSpecialValueText("all eligible")
        self.spin.setMinimumWidth(110)
        self.spin.setValue(self._n_default)
        row.addWidget(self.spin)
        row.addWidget(label("messages", "muted"))
        self.waiting = label("", "small")
        row.addWidget(self.waiting, 1)
        self.content.addLayout(row)
        # ---- accounts
        self.acct_box = QVBoxLayout()
        self.acct_box.setSpacing(6)
        self.content.addWidget(label("Sending accounts", "section"))
        self.content.addLayout(self.acct_box)
        self.rotate_note = label("", "small", wrap=True)
        self.content.addWidget(self.rotate_note)
        # ---- summary / previews / skips / warnings
        self.summary = label("", "h3", wrap=True)
        self.content.addWidget(self.summary)
        self.first_title = label("First messages", "section")
        self.content.addWidget(self.first_title)
        self.previews = QVBoxLayout()
        self.previews.setSpacing(6)
        self.content.addLayout(self.previews)
        self.skips = QVBoxLayout()
        self.skips.setSpacing(2)
        self.content.addLayout(self.skips)
        self.notes = QVBoxLayout()
        self.notes.setSpacing(6)
        self.content.addLayout(self.notes)

        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = button("Start sending", "play", "primary")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self._start)
        self.buttons.addWidget(cancel)
        self.buttons.addWidget(self.ok_btn)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self.recompute)
        self.spin.valueChanged.connect(lambda _v: self._debounce.start())
        self._build_accounts()
        self.recompute()

    # ---- accounts
    def _build_accounts(self) -> None:
        self._checks: dict[str, QCheckBox] = {}
        self._badges: dict[str, Badge] = {}
        self._bars: dict[str, CapBar] = {}
        self._labels: dict[str, Any] = {}
        for a in self.rt.accounts(self.channel):
            r = QHBoxLayout()
            r.setSpacing(10)
            cb = QCheckBox(a.label)
            cb.setChecked(a.id in self._selected)
            cb.setMinimumWidth(190)
            cb.toggled.connect(lambda _c: self._debounce.start())
            self._checks[a.id] = cb
            r.addWidget(cb)
            badge = Badge(a.status_text, role="success" if a.usable else "warning")
            r.addWidget(badge)
            self._badges[a.id] = badge
            bar = CapBar()
            self._bars[a.id] = bar
            r.addWidget(bar, 1)
            lb = label("", "small")
            lb.setMinimumWidth(150)
            self._labels[a.id] = lb
            r.addWidget(lb)
            w = QWidget()
            w.setLayout(r)
            self.acct_box.addWidget(w)
        if not self._checks:
            self.acct_box.addWidget(label(f"No {CHANNEL_NAME[self.channel]} account is set up yet.", "muted"))

    def selected_accounts(self) -> list[str]:
        return [i for i, cb in self._checks.items() if cb.isChecked()]

    # ---- compute
    def recompute(self) -> None:
        self._debounce.stop()
        self._token += 1
        token = self._token
        n, sel = self.spin.value(), self.selected_accounts()
        self.ok_btn.setEnabled(False)
        rotate = len(sel) > 1

        def job() -> Preflight:
            return self.rt.preflight(self.channel, n, sel or None, rotate, self.campaign_id, self.limits)
        self.ctx.run(job, on_result=lambda pf, t=token: self._got(t, pf),
                     on_error=lambda msg: self.summary.setText(msg))

    def compute_now(self) -> Preflight:
        """Synchronous variant (tests / screenshots)."""
        sel = self.selected_accounts()
        pf = self.rt.preflight(self.channel, self.spin.value(), sel or None, len(sel) > 1, self.campaign_id,
                               self.limits)
        self._token += 1
        self._render(pf)
        return pf

    def _got(self, token: int, pf: Preflight) -> None:
        if token == self._token:
            self._render(pf)

    def _clear(self, lay: QVBoxLayout) -> None:
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def _render(self, pf: Preflight) -> None:
        self.pf = pf
        usage = {u["id"]: u for u in pf.accounts}
        for aid, u in usage.items():
            if aid in self._bars:
                self._bars[aid].set_value(u["sent_today"], u["cap"])
                self._labels[aid].setText(f"{u['sent_today']} / {u['cap']} today · {u['remaining']} left")
                b = self._badges[aid]
                b.set(u["status_text"], role=_status_role(u))
        self.waiting.setText(f"{pf.pending:,} waiting in the queue")
        self.rotate_note.setText("Messages rotate round-robin between the ticked accounts; each keeps its own daily "
                                 "limit." if len(self.selected_accounts()) > 1 else "")
        self.rotate_note.setVisible(bool(self.rotate_note.text()))
        if pf.planned:
            self.summary.setText(f"LeadOutreach will send {pf.planned:,} message{'s' if pf.planned != 1 else ''} · "
                                 f"about {pf.duration_text()}"
                                 + (" (starts after quiet hours)" if pf.quiet_now else ""))
        else:
            self.summary.setText("Nothing to send right now.")
        self._clear(self.previews)
        for m in pf.first:
            self.previews.addWidget(_MessageCard(m, self.channel))
        self.first_title.setVisible(bool(pf.first))
        self._clear(self.skips)
        if pf.skip_lines:
            n = sum(c for _, c, _t in pf.skip_lines)
            self.skips.addWidget(label(f"{n:,} queued message{'s' if n != 1 else ''} will be skipped:", "small"))
            for _k, c, t in pf.skip_lines:
                self.skips.addWidget(label(f"   {c:,}  {t}", "small"))
        self._clear(self.notes)
        for text, role in [(b, "danger") for b in pf.blockers] + [(w, "warning") for w in pf.warnings]:
            box = QFrame()
            set_prop(box, "notice", role)
            bl = QHBoxLayout(box)
            bl.setContentsMargins(12, 8, 12, 8)
            bl.addWidget(label(text, None, wrap=True))
            self.notes.addWidget(box)
        self.ok_btn.setEnabled(pf.can_start and not self._busy_start)
        self.ok_btn.setText(f"Start sending {pf.planned:,}" if pf.planned else "Start sending")
        QTimer.singleShot(0, self._fit)
        self.computed.emit(pf)

    def _fit(self) -> None:
        lay = self.layout()
        if lay is not None:
            lay.activate()
        self.adjustSize()

    # ---- start
    def _start(self) -> None:
        if not self.pf or not self.pf.can_start or self._busy_start:
            return
        self._busy_start = True
        sel = self.selected_accounts()
        n = self.spin.value()
        self.params = {"max_messages": n or None, "accounts": sel or None, "rotate": len(sel) > 1,
                       "campaign_id": self.campaign_id, "limits": self.limits}
        self.accept()


def run_preflight(ctx, channel: str, n: int | None = None, accounts: list[str] | None = None,
                  rotate: bool | None = None, campaign_id: int | None = None, resume: bool = False,
                  parent: QWidget | None = None, limits: Any = None) -> tuple[bool, str]:
    """Show the pre-flight dialog and, only if the user presses 'Start sending', start the guarded run.
    Returns (started, message). This is the ONLY way a manual run starts."""
    from PySide6.QtWidgets import QDialog
    rt = runtime.of(ctx)
    if rt.controller.is_active(channel):
        return False, "Already running."
    dlg = PreflightDialog(ctx, channel, n, accounts, rotate, campaign_id, resume, parent, limits)
    if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.params:
        return False, ""
    ok, msg = rt.controller.start(channel, **dlg.params)
    if not ok and msg:
        ctx.toast(msg, "warning", timeout=6000)
    return ok, msg
