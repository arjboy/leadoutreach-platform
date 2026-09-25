"""Runner controls (Start / Pause / Resume / Stop), live status line and today's counters for one channel,
plus the 'Connect WhatsApp / Email' callout shown while a channel is not connected."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .. import runtime, theme
from .badge import Badge
from .base import Card, button, label, set_prop

CHANNEL_NAME = {"whatsapp": "WhatsApp", "email": "Email"}


class CapBar(QWidget):
    """Slim progress bar: today's sends against the daily cap."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._v, self._max = 0, 1
        theme.on_change(lambda *_: self.update(), self)

    def set_value(self, v: int, mx: int) -> None:
        self._v, self._max = v, max(1, mx)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, 6)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c("border"))
        p.drawRoundedRect(r, 3, 3)
        frac = min(1.0, self._v / self._max)
        if frac > 0:
            p.setBrush(theme.c("danger" if frac >= 1 else "accent"))
            p.drawRoundedRect(QRectF(0, 0, max(6.0, r.width() * frac), r.height()), 3, 3)
        p.end()


class ConnectCallout(QFrame):
    """'WhatsApp isn't connected' banner with actions that lead to Settings."""
    settingsRequested = Signal(str)     # settings section key
    reconnectRequested = Signal()

    def __init__(self, channel: str) -> None:
        super().__init__()
        self.channel = channel
        set_prop(self, "notice", "info")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(12)
        self.text = label("", None, wrap=True)
        lay.addWidget(self.text, 1)
        self.b_reconnect = button("Reconnect", None, None, "sm")
        self.b_reconnect.clicked.connect(self.reconnectRequested)
        self.b_open = button(f"Connect {CHANNEL_NAME[channel]}", "arrow-right", "primary", "sm")
        self.b_open.clicked.connect(lambda: self.settingsRequested.emit("whatsapp" if channel == "whatsapp"
                                                                        else "email"))
        lay.addWidget(self.b_reconnect)
        lay.addWidget(self.b_open)

    def set_state(self, kind: str, text: str, can_reconnect: bool = False) -> None:
        set_prop(self, "notice", "warning" if kind == "attention" else "info")
        self.text.setText(text)
        self.b_reconnect.setVisible(can_reconnect)
        self.b_open.setText("Sign in again" if kind == "attention" else f"Connect {CHANNEL_NAME[self.channel]}")


class RunnerStrip(Card):
    def __init__(self, ctx, channel: str) -> None:
        super().__init__(padding=16, spacing=8)
        self.ctx = ctx
        self.channel = channel
        self.rt = runtime.of(ctx)
        self.ctl = self.rt.controller
        top = QHBoxLayout()
        top.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.state_badge = Badge("Idle", role="neutral")
        self.status = label("", "h3")
        line.addWidget(self.state_badge)
        line.addWidget(self.status, 1)
        col.addLayout(line)
        self.detail = label("", "small")
        col.addWidget(self.detail)
        top.addLayout(col, 1)
        self.auto = QCheckBox("Resume automatically")
        self.auto.setToolTip("If sending stops because the daily cap was reached, restart it the next day within "
                             "your allowed hours. A manual Stop is never restarted.")
        self.auto.setChecked(self.rt.scheduler.auto_resume)
        self.auto.toggled.connect(self.rt.scheduler.set_auto_resume)
        top.addWidget(self.auto)
        self.b_start = button("Start sending…", "play", "primary")
        self.b_pause = button("Pause", "pause")
        self.b_resume = button("Resume", "play", "primary")
        self.b_stop = button("Stop", "stop")
        for b in (self.b_start, self.b_pause, self.b_resume, self.b_stop):
            top.addWidget(b)
        self.add(top)
        bar = QHBoxLayout()
        bar.setSpacing(12)
        self.bar = CapBar()
        self.bar_lbl = label("", "small")
        bar.addWidget(self.bar, 1)
        bar.addWidget(self.bar_lbl)
        self.add(bar)

        self.b_start.clicked.connect(self.start)
        self.b_pause.clicked.connect(lambda: self.ctl.pause(channel))
        self.b_resume.clicked.connect(lambda: self.ctl.resume(channel))
        self.b_stop.clicked.connect(lambda: self.ctl.stop(channel))
        self.ctl.statusChanged.connect(self._maybe_update)
        self.ctl.stateChanged.connect(self._maybe_update)
        self.ctl.runFinished.connect(self._finished)
        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self.update_view)
        self.tick.start()
        self.update_view()

    def _maybe_update(self, channel: str) -> None:
        if channel == self.channel:
            self.update_view()

    def start(self) -> None:
        """'Start sending' always goes through the pre-flight dialog: nothing is sent until the user says Start."""
        from .preflight_dialog import run_preflight
        run_preflight(self.ctx, self.channel, parent=self.window() if self.window() is not self else None)
        self.update_view()

    def _finished(self, channel: str, reason: str, message: str) -> None:
        if channel != self.channel:
            return
        st = self.ctl.states[channel]
        if reason in ("cancelled",):
            return
        kind = "success" if reason == "queue_empty" else "warning"
        self.ctx.toast(f"{CHANNEL_NAME[channel]}: {message or reason}  ({st.sent} sent, {st.failed} failed)", kind,
                       timeout=7000)

    def update_view(self) -> None:
        ch = self.channel
        state = self.ctl.state(ch)
        st = self.ctl.states[ch]
        text = self.ctl.status_text(ch)
        self.status.setText(text)
        badge = {"idle": ("Idle", "neutral"), "running": ("Running", "success"), "paused": ("Paused", "warning"),
                 "finished": ("Stopped", "neutral")}[state]
        if state == "running" and st.waiting_reason == "quiet_hours":
            badge = ("Quiet hours", "info")
        elif state == "running" and st.waiting_reason == "daily_cap":
            badge = ("Daily cap", "danger")
        elif state == "finished" and st.reason == "daily_cap":
            badge = ("Daily cap", "danger")
        elif state == "finished" and st.reason == "queue_empty":
            badge = ("Done", "success")
        elif state == "finished" and st.reason in ("aborted", "error", "channel_unavailable"):
            badge = ("Paused: needs attention", "danger")
        elif state == "finished" and st.reason == "batch_done":
            badge = ("Batch done", "success")
        self.state_badge.set(*badge[:1], role=badge[1])
        c = self.ctl.counters(ch)
        bits = [f"{c['pending']:,} pending"]
        if c["failed"]:
            bits.append(f"{c['failed']:,} failed")
        if state != "idle" and (st.sent or st.failed or st.skipped):
            bits.append(f"this run: {st.sent} sent" + (f", {st.skipped} skipped" if st.skipped else ""))
        self.detail.setText(" · ".join(bits))
        self.bar.set_value(c["sent_today"], c["cap"])
        self.bar_lbl.setText(f"Today {c['sent_today']} / {c['cap']}")
        active = self.ctl.is_active(ch)
        self.b_start.setVisible(not active)
        self.b_start.setEnabled(c["pending"] > 0)
        self.b_start.setToolTip("" if c["pending"] else "Add leads to the queue first")
        self.b_pause.setVisible(state == "running")
        self.b_resume.setVisible(state == "paused")
        self.b_stop.setVisible(active)
        self.b_start.setText("Start sending…" if state != "finished" else "Start again…")
        if self.auto.isChecked() != self.rt.scheduler.auto_resume:
            self.auto.blockSignals(True)
            self.auto.setChecked(self.rt.scheduler.auto_resume)
            self.auto.blockSignals(False)
