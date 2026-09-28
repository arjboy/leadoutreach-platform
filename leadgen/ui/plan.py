"""The UI's view of the license plan: ``ctx.plan``.

Wraps :mod:`leadgen.entitlements` (what the license allows) and :mod:`leadgen.services.usage_meter` (what has been
used) for widgets, and tells them when either changed:

    plan.changed        entitlements (limits / features) or the license summary changed
    plan.usageChanged   counters may have changed (leads saved, a message sent, a search started)

A server-side change reaches the running app through the licensing client (next license check, or at once when the
server pushes a refresh): the client calls ``entitlements.notify_changed()`` from its worker thread and this object
re-emits it on the UI thread. Nothing here imports the licensing package.
"""
from __future__ import annotations

import weakref

from PySide6.QtCore import QObject, QTimer, Qt, Signal

from .. import branding, entitlements as ents
from ..services import usage_meter

USAGE_POLL_MS = 5000


class PlanState(QObject):
    changed = Signal()
    usageChanged = Signal()
    _pushed = Signal()                  # emitted from any thread by entitlements.notify_changed()

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.ctx = ctx
        self._last = ents.current()
        self._grace: str | None = None
        self._pushed.connect(self._on_pushed, Qt.ConnectionType.QueuedConnection)
        ref = weakref.ref(self)

        def listener() -> None:
            me = ref()
            if me is not None:
                me._pushed.emit()
        self._listener = listener
        ents.add_listener(listener)
        ctx.leadsChanged.connect(self.usageChanged)
        self._timer = QTimer(self)
        self._timer.setInterval(USAGE_POLL_MS)
        self._timer.timeout.connect(self.usageChanged)
        self._timer.start()
        self.destroyed.connect(lambda *_: ents.remove_listener(listener))

    # ---- queries
    def ent(self) -> ents.Entitlements:
        return ents.current()

    def allows(self, feature: str) -> bool:
        return self.ent().allows(feature)

    def limit(self, name: str) -> int | None:
        return self.ent().limit(name)

    def meter(self) -> usage_meter.UsageMeter:
        return usage_meter.meter_for(self.ctx.repo)

    def snapshot(self) -> list[dict]:
        try:
            return self.meter().snapshot(self.ent())
        except Exception:  # noqa: BLE001 - a counter hiccup must never break a page
            return []

    def row(self, name: str) -> dict | None:
        return next((r for r in self.snapshot() if r["name"] == name), None)

    def project_reason(self) -> str:
        """'' when a new project may be created, else the friendly refusal text."""
        lim = self.limit("projects")
        if lim is None:
            return ""
        try:
            n = len(self.ctx.repo.list_projects(include_archived=True))
        except Exception:  # noqa: BLE001
            return ""
        return ents.project_limit_message(lim) if n >= lim else ""

    def account_reason(self, kind: str) -> str:
        """kind 'whatsapp' | 'email': '' when another account may be added, else the refusal text."""
        name = "whatsapp_accounts" if kind == "whatsapp" else "email_accounts"
        lim = self.limit(name)
        if lim is None:
            return ""
        try:
            if kind == "whatsapp":
                n = len(self.ctx.repo.list_wa_accounts())
            else:
                from ..services import email_auth
                n = len(email_auth.list_accounts(self.ctx.repo))
        except Exception:  # noqa: BLE001
            return ""
        return ents.account_limit_message("WhatsApp" if kind == "whatsapp" else "email", lim) if n >= lim else ""

    @property
    def plan_name(self) -> str:
        return self.ent().plan_name or ""

    @property
    def grace_text(self) -> str | None:
        """Set while the license is past its end date but inside its grace period (a slim warning banner shows it)."""
        return self._grace

    def set_grace(self, text: str | None) -> None:
        if text != self._grace:
            self._grace = text
            self.changed.emit()

    # ---- updates
    def refresh(self) -> bool:
        """Re-read the entitlements; emits ``changed`` when they differ from the last seen. Returns True if so."""
        cur = ents.current()
        if cur == self._last:
            return False
        self._last = cur
        self.changed.emit()
        self.usageChanged.emit()
        return True

    def _on_pushed(self) -> None:
        self.refresh()
        self.usageChanged.emit()

    # ---- the "See plans" action
    def see_plans(self) -> None:
        url = getattr(branding, "PLANS_URL", "")
        from .announcements import open_url
        if url and open_url(url):
            return
        self.ctx.toast("To change your plan, please contact support.", "info", timeout=6000)
