"""Outreach: send WhatsApp and email messages slowly and safely.

Structure: a channel switch (WhatsApp | Email) in the header; each channel has a connect callout, the runner strip
(Start / Pause / Resume / Stop, live status, today's counters) and two sections, Queue and Templates.
The runner itself lives in ``ui/runtime.py`` and survives leaving this page.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, QTimer
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from .. import registry, runtime
from ..widgets.badge import Badge
from ..widgets.base import Segmented, button, set_prop
from ..widgets.enqueue_dialog import EnqueueDialog
from ..widgets.outreach_queue import QueuePanel
from ..widgets.runner_strip import CHANNEL_NAME, ConnectCallout, RunnerStrip
from ..widgets.template_editor import TemplatesPanel
from ..widgets.account_chips import AccountChips
from ..widgets.banners import PausedBanner, ReviewBanner, ReviewDialog
from ..widgets.plan_widgets import FeatureGate, lock_widget
from ..widgets.privacy_panel import PrivacyPanel
from ..widgets.schedules_panel import SchedulesPanel
from ..widgets.status_panel import MessagingStatusPanel
from .base import Page

CHANNELS = ("whatsapp", "email")
BADGE_ROLE = {"connected": "success", "starting": "info", "disconnected": "neutral", "attention": "warning"}


def _risk_notice(ctx):
    """The WhatsApp risk notice, reusing the panel's wording and its 'got it' flag."""
    from ..widgets import whatsapp_panel as wp

    if ctx.setting(wp.NOTICE_KEY):
        return None
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFrame, QLabel
    box = QFrame()
    set_prop(box, "notice", "warning")
    lay = QHBoxLayout(box)
    lay.setContentsMargins(14, 10, 12, 10)
    txt = QLabel(wp.NOTICE_TEXT)
    txt.setWordWrap(True)
    txt.setTextFormat(Qt.TextFormat.RichText)
    ok = button("Got it", None, None, "sm")

    def ack() -> None:
        ctx.set_setting(wp.NOTICE_KEY, "1")
        box.hide()
    ok.clicked.connect(ack)
    lay.addWidget(txt, 1)
    lay.addWidget(ok)
    return box


class CurrentStack(QStackedWidget):
    """A QStackedWidget is as tall as its tallest page. This one sizes itself from the visible page only, so a tall
    Templates editor does not make the Queue (or the whole page) scroll."""

    def sizeHint(self) -> QSize:  # noqa: N802
        w = self.currentWidget()
        return w.sizeHint() if w is not None else super().sizeHint()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        w = self.currentWidget()
        return w.minimumSizeHint() if w is not None else super().minimumSizeHint()


class ChannelView(QWidget):
    def __init__(self, ctx, channel: str) -> None:
        super().__init__()
        self.ctx, self.channel = ctx, channel
        self.rt = runtime.of(ctx)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        self.chips = AccountChips(ctx, channel)
        lay.addWidget(self.chips)
        self.callout = ConnectCallout(channel)
        self.callout.settingsRequested.connect(lambda key: ctx.navigate("settings", section=key))
        self.callout.reconnectRequested.connect(self._reconnect)
        lay.addWidget(self.callout)
        self.notice = _risk_notice(ctx) if channel == "whatsapp" else None
        if self.notice is not None:
            lay.addWidget(self.notice)
        self.strip = RunnerStrip(ctx, channel)
        lay.addWidget(self.strip)
        row = QHBoxLayout()
        self.sections = Segmented([("queue", "Queue"), ("templates", "Templates"), ("schedules", "Schedules")], "queue")
        row.addWidget(self.sections)
        row.addStretch(1)
        self.b_settings = button("Limits and account", "sliders", "ghost", "sm")
        self.b_settings.clicked.connect(lambda: ctx.navigate("settings", section=channel))
        row.addWidget(self.b_settings)
        lay.addLayout(row)
        self.stack = CurrentStack()
        self.queue = QueuePanel(ctx, channel)
        self.templates = TemplatesPanel(ctx, channel)
        self.schedules = SchedulesPanel(ctx, channel)
        self.queue.setMinimumHeight(430)
        self.stack.addWidget(self.queue)
        self.stack.addWidget(self.templates)
        self.stack.addWidget(FeatureGate(ctx, "schedules", self.schedules,
                                         text="Recurring sends aren't part of your plan. Start runs manually from "
                                              "the Queue instead."))
        lay.addWidget(self.stack, 1)
        self.sections.changed.connect(self.show_section)
        lock_widget(ctx, self.sections._buttons["schedules"], "schedules", icon=False)

        self.rt.controller.queueChanged.connect(self.queue.schedule_refresh)
        self.queue.changed.connect(self.strip.update_view)
        self.rt.whatsappStatusChanged.connect(lambda _s: self.refresh_connection())
        ctx.settingsChanged.connect(lambda k: self.refresh_connection() if k == "email_accounts" else None)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh_connection)
        self.timer.start()
        self.refresh_connection()

    def show_section(self, key: str) -> None:
        self.sections.set_value(key)
        self.stack.setCurrentIndex({"queue": 0, "templates": 1, "schedules": 2}.get(key, 0))
        self.stack.updateGeometry()
        self.ctx.set_setting(f"ui.outreach_section.{self.channel}", key)

    def _reconnect(self) -> None:
        self.rt.whatsapp_connect()
        self.refresh_connection()

    def connection(self) -> tuple[str, str]:
        return self.rt.channel_status(self.channel)

    def refresh_connection(self) -> None:
        kind, text = self.connection()
        if kind == "connected":
            self.callout.hide()
        else:
            saved = self.channel == "whatsapp" and not self.rt.has_session() and self.rt.wa_saved_login()
            if self.channel == "whatsapp":
                msg = {"starting": "Connecting to WhatsApp… this takes a few seconds.",
                       "disconnected": "Connect WhatsApp to start sending. You scan a QR code once and LeadOutreach "
                                       "remembers the login."}.get(kind, text)
                if saved:
                    msg = "WhatsApp is not started yet. Reconnect to use your saved login."
            else:
                msg = ("Connect an email account to start sending. Sign in with Google, or add an SMTP account "
                       "with an app password." if kind == "disconnected" else text + ".")
            self.callout.set_state(kind, msg, can_reconnect=saved)
            self.callout.b_open.setVisible(kind != "starting")
            self.callout.show()

    def refresh_all(self) -> None:
        self.queue._apply()
        self.strip.update_view()
        self.templates.update_preview()
        self.refresh_connection()


class OutreachPage(Page):
    key = "outreach"

    def __init__(self, ctx) -> None:
        super().__init__(ctx, "Outreach", "Queue messages, review them, then send at a safe pace.", scroll=True)
        self.rt = runtime.of(ctx)
        self.privacy = PrivacyPanel(ctx)
        self.body.addWidget(self.privacy)
        self.review_banner = ReviewBanner()
        self.review_banner.reviewRequested.connect(self.open_review)
        self.body.addWidget(self.review_banner)
        self.paused: dict[str, PausedBanner] = {}
        for ch in CHANNELS:
            b = PausedBanner(ch)
            b.resumeRequested.connect(self.resume_fault)
            b.dismissed.connect(self.dismiss_fault)
            self.paused[ch] = b
            self.body.addWidget(b)
        self.status = MessagingStatusPanel(ctx)
        self.body.addWidget(self.status)
        ctl = self.rt.controller
        ctl.faultChanged.connect(lambda _c: self.refresh_banners())
        ctl.reviewChanged.connect(self.refresh_banners)
        ctl.queueChanged.connect(self.refresh_banners)
        self.conn = Badge("", role="neutral")
        self.header_actions.addWidget(self.conn)
        self.switch = Segmented([("whatsapp", "WhatsApp"), ("email", "Email")],
                                ctx.setting("ui.outreach_channel", "whatsapp") or "whatsapp")
        self.header_actions.addWidget(self.switch)
        self.stack = CurrentStack()
        self.views: dict[str, ChannelView] = {}
        for ch in CHANNELS:
            v = ChannelView(ctx, ch)
            self.views[ch] = v
            self.stack.addWidget(v)
            v.show_section(ctx.setting(f"ui.outreach_section.{ch}", "queue") or "queue")
        self.body.addWidget(self.stack, 1)
        self.switch.changed.connect(self.show_channel)
        self.show_channel(self.switch.value() or "whatsapp")
        self.rt.whatsappStatusChanged.connect(lambda _s: self._update_badge())
        ctx.settingsChanged.connect(lambda k: self._update_badge() if k == "email_accounts" else None)
        for sig in ("activeProjectChanged", "projectsChanged"):
            s = getattr(ctx, sig, None)
            if s is not None:
                s.connect(lambda *_: self.refresh_all())
        ctx.leadsChanged.connect(self._leads_changed)
        self._dirty = False
        self.badge_timer = QTimer(self)
        self.badge_timer.setInterval(2000)
        self.badge_timer.timeout.connect(self._update_badge)
        self.badge_timer.start()

    def refresh_banners(self) -> None:
        ctl = self.rt.controller
        self.review_banner.set_count(ctl.review_count())
        for ch, b in self.paused.items():
            b.set_fault(None if ctl.is_active(ch) else ctl.fault(ch))

    def open_review(self) -> None:
        dlg = ReviewDialog(self.ctx)
        dlg.resolved.connect(lambda _n: (self.refresh_banners(), self.status.refresh_now(), self.refresh_all()))
        dlg.exec()

    def resume_fault(self, channel: str) -> None:
        """One-click resume: the pre-flight dialog opens with the paused run's settings; nothing sends until Start."""
        from ..widgets.preflight_dialog import run_preflight
        f = self.rt.controller.fault(channel) or {}
        p = f.get("params") or {}
        run_preflight(self.ctx, channel, p.get("max_messages"), p.get("accounts"), p.get("rotate"),
                      p.get("campaign_id"), resume=True, parent=self.window())
        self.refresh_banners()

    def dismiss_fault(self, channel: str) -> None:
        self.rt.controller.dismiss_fault(channel)
        self.refresh_banners()

    def _leads_changed(self) -> None:
        self._dirty = True
        if self.isVisible():
            self.refresh_all()

    def channel(self) -> str:
        return self.switch.value() or "whatsapp"

    def view(self, channel: str | None = None) -> ChannelView:
        return self.views[channel or self.channel()]

    def show_channel(self, ch: str) -> None:
        self.switch.set_value(ch)
        self.stack.setCurrentWidget(self.views[ch])
        self.stack.updateGeometry()
        self.ctx.set_setting("ui.outreach_channel", ch)
        self._update_badge()

    def _update_badge(self) -> None:
        kind, text = self.rt.channel_status(self.channel())
        role = BADGE_ROLE.get(kind, "neutral")
        if kind == "disconnected":
            text = f"{CHANNEL_NAME[self.channel()]} not connected"
        self.conn.set(text if len(text) < 44 else text[:41] + "…", role=role)

    def refresh_all(self) -> None:
        self.refresh_banners()
        self.status.refresh_now()
        for v in self.views.values():
            v.refresh_all()
        self._update_badge()
        self._dirty = False

    def on_show(self) -> None:
        self.refresh_all()

    def on_navigate(self, payload: dict[str, Any]) -> None:
        if payload.get("channel") in CHANNELS:
            self.show_channel(payload["channel"])
        v = self.view()
        if payload.get("section") in ("queue", "templates", "schedules"):
            v.show_section(payload["section"])
        if "campaign_id" in payload:
            v.show_section("queue")
            v.queue.set_campaign(payload["campaign_id"])
        if payload.get("status"):
            v.queue.filter.set_value(payload["status"])
            v.queue._apply()

    def focus_search(self) -> bool:
        v = self.view()
        if v.stack.currentIndex() == 0:
            v.queue.search.setFocus()
            return True
        return False

    def save_state(self) -> None:
        self.ctx.set_setting("ui.outreach_channel", self.channel())


def create(ctx) -> OutreachPage:
    return OutreachPage(ctx)


# ---------------------------------------------------------------------------
# Leads -> queue hook
# ---------------------------------------------------------------------------
def open_enqueue(ctx, lead_ids: list[int], run: bool = True, check: bool | None = None) -> EnqueueDialog | None:
    """Show the 'Add to outreach queue' dialog for these leads. With ``run=False`` return it un-shown (tests).

    Before the dialog, leads we already reached out to (any channel / project / account) trigger the
    'already outreached' warning: the user removes them from the queue (default) or explicitly keeps them."""
    if not lead_ids:
        return None
    lead_ids = list(lead_ids)
    allow_resend = False
    if check if check is not None else run:
        from ..widgets.history_warning_dialog import check_before_queueing
        res = check_before_queueing(ctx, lead_ids, getattr(ctx, "window", None))
        if res is None:
            return None
        lead_ids, allow_resend = res
        if not lead_ids:
            ctx.toast("Every selected lead was already contacted, so nothing was added.", "info")
            return None
    dlg = EnqueueDialog(ctx, lead_ids, getattr(ctx, "window", None), allow_resend=allow_resend)
    dlg.accepted.connect(lambda d=dlg: enqueued(ctx, d))
    if run:
        dlg.exec()
    return dlg


def enqueued(ctx, dlg: EnqueueDialog) -> None:
    counts = dlg.result_counts or {}
    n = counts.get("queued", 0)
    ctx.toast(f"{n:,} message{'s' if n != 1 else ''} added to the {CHANNEL_NAME[dlg.channel]} queue", "success",
              action=("Open queue", lambda: ctx.navigate("outreach", channel=dlg.channel, section="queue")))
    try:
        ctx.leadsChanged.emit()
    except Exception:  # noqa: BLE001
        pass
    rt = runtime.of(ctx)
    rt.controller.queueChanged.emit()


def connect_leads_page(ctx, page) -> None:
    sig = getattr(page, "queueRequested", None)
    if sig is not None and not getattr(page, "_f2_queue_connected", False):
        sig.connect(lambda ids, c=ctx: open_enqueue(c, list(ids)))
        page._f2_queue_connected = True


def install_queue_hook() -> None:
    """Wrap the 'leads' page factory so ``LeadsPage.queueRequested`` opens the enqueue dialog (idempotent)."""
    from . import register_core_pages

    register_core_pages()
    spec = registry.page("leads")
    if spec is None or spec.factory is None or getattr(spec.factory, "_f2_hooked", False):
        return
    orig = spec.factory

    def hooked(ctx):
        page = orig(ctx)
        connect_leads_page(ctx, page)
        return page
    hooked._f2_hooked = True  # type: ignore[attr-defined]
    spec.factory = hooked


registry.register_page("outreach", "Outreach", "send", create, 40)
install_queue_hook()
