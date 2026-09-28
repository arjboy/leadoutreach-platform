"""Campaigns: a Kanban board of the active project's leads (New / Contacted / Replied / Won / Lost)
with a strip of the project's outreach campaigns above it."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from ...db.repo import PIPELINES, SCORES
from ...services import kanban
from .. import icons, registry, runtime
from ..widgets.badge import Badge
from ..widgets.base import ElidedLabel, button, label
from ..widgets.empty_state import EmptyState
from ..widgets.kanban import Column
from .base import Page
from .leads_filters import MultiPill

CAMPAIGN_ROLE = {"Sending": "success", "Queued": "info", "Completed": "violet", "Draft": "neutral"}


class CampaignCard(QFrame):
    def __init__(self, s: dict[str, Any], on_open) -> None:
        super().__init__()
        self.setProperty("card", True)
        self.setFixedWidth(260)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.s = s
        self._open = on_open
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        ic = label("")
        ic.setPixmap(icons.pixmap("mail" if s["channel"] == "email" else "message", "text_muted", 16))
        top.addWidget(ic)
        name = ElidedLabel(s["name"], "h3")
        top.addWidget(name, 1)
        top.addWidget(Badge(s["status"], role=CAMPAIGN_ROLE.get(s["status"], "neutral")))
        lay.addLayout(top)
        bits = [f"{s['sent']:,} sent"]
        if s["failed"]:
            bits.append(f"{s['failed']:,} failed")
        if s["pending"]:
            bits.append(f"{s['pending']:,} pending")
        lay.addWidget(label(" · ".join(bits), "small"))
        lay.addWidget(label("WhatsApp" if s["channel"] == "whatsapp" else "Email", "faint"))

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self._open(self.s["id"], self.s["channel"])
        super().mouseReleaseEvent(e)


class CampaignsPage(Page):
    key = "campaigns"

    def __init__(self, ctx) -> None:
        super().__init__(ctx, "Campaigns", "Drag leads between stages as conversations move forward.")
        self.filters: dict[str, Any] = {}
        self.b_outreach = button("Outreach", "send", None)
        self.b_outreach.clicked.connect(lambda: ctx.navigate("outreach"))
        self.header_actions.addWidget(self.b_outreach)

        # campaigns strip
        self.strip_wrap = QFrame()
        sl = QVBoxLayout(self.strip_wrap)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(8)
        self.strip_title = label("Outreach campaigns", "section")
        sl.addWidget(self.strip_title)
        self.strip_scroll = QScrollArea()
        self.strip_scroll.setWidgetResizable(True)
        self.strip_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.strip_scroll.setFixedHeight(104)
        self.strip_inner = QWidget()
        self.strip_inner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.strip_row = QHBoxLayout(self.strip_inner)
        self.strip_row.setContentsMargins(0, 0, 0, 6)
        self.strip_row.setSpacing(12)
        self.strip_scroll.setWidget(self.strip_inner)
        self.strip_inner.setStyleSheet("background: transparent;")
        self.strip_scroll.viewport().setStyleSheet("background: transparent;")
        sl.addWidget(self.strip_scroll)
        self.body.addWidget(self.strip_wrap)

        # filter chips
        self.chips = QHBoxLayout()
        self.chips.setSpacing(6)
        self.f_score = MultiPill("Score", "flame", list(SCORES))
        self.f_city = MultiPill("City", "map-pin", self._distinct_city, searchable=True)
        self.f_tag = MultiPill("Tag", "tag", self._distinct_tags, searchable=True)
        for pill in (self.f_score, self.f_city, self.f_tag):
            pill.changed.connect(self._filters_changed)
            self.chips.addWidget(pill)
        self.clear_btn = button("Clear filters", variant="ghost", size="sm")
        self.clear_btn.clicked.connect(self.clear_filters)
        self.clear_btn.hide()
        self.chips.addWidget(self.clear_btn)
        self.chips.addStretch(1)
        self.total_lbl = label("", "small")
        self.chips.addWidget(self.total_lbl)
        self.body.addLayout(self.chips)

        # board
        self.stack = QStackedWidget()
        self.board = QWidget()
        bl = QHBoxLayout(self.board)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(12)
        self.columns: dict[str, Column] = {}
        for p in PIPELINES:
            col = Column(ctx.repo, p)
            col.model.dropped = self.on_dropped
            col.view.doubleClickedLead.connect(self.open_lead)
            self.columns[p] = col
            bl.addWidget(col, 1)
        self.empty = EmptyState("No leads to organise yet", "Find leads, or import a spreadsheet, and they will "
                                "appear here as New.", kind="table", action=("Find leads", lambda: ctx.navigate("search")),
                                action_icon="search")
        self.stack.addWidget(self.board)
        self.stack.addWidget(self.empty)
        self.body.addWidget(self.stack, 1)

        ctx.leadsChanged.connect(self._external_change)
        for sig in ("activeProjectChanged", "projectsChanged"):
            s = getattr(ctx, sig, None)
            if s is not None:
                s.connect(lambda *_: self.reload())
        rt = runtime.of(ctx)
        rt.controller.queueChanged.connect(self._queue_changed)
        self._suppress = False
        self._loaded = False
        self.reload()

    # ---- filters ----
    def project_id(self) -> int | None:
        return runtime.active_project(self.ctx)

    def _distinct_city(self) -> list[str]:
        try:
            return self.ctx.repo.distinct_values("city", self.project_id())
        except Exception:  # noqa: BLE001
            return []

    def _distinct_tags(self) -> list[str]:
        try:
            rows = self.ctx.repo._q("SELECT tags FROM leads WHERE tags != ''" +
                                    (" AND project_id = ?" if self.project_id() is not None else "") + " LIMIT 5000",
                                    [self.project_id()] if self.project_id() is not None else [])
        except Exception:  # noqa: BLE001
            return []
        tags: dict[str, int] = {}
        for r in rows:
            for t in (r["tags"] or "").split(","):
                if t.strip():
                    tags[t.strip()] = tags.get(t.strip(), 0) + 1
        return sorted(tags, key=lambda t: (-tags[t], t))

    def current_filters(self) -> dict[str, Any]:
        f: dict[str, Any] = {}
        if self.project_id() is not None:
            f["project_id"] = self.project_id()
        if self.f_score.value():
            f["score"] = self.f_score.value()
        if self.f_city.value():
            f["city"] = self.f_city.value()
        tags = self.f_tag.value()
        if tags:
            f["tag"] = tags[0]      # repo supports one tag; the pill is single-purpose in practice
        return f

    def _filters_changed(self) -> None:
        self.clear_btn.setVisible(bool(self.f_score.value() or self.f_city.value() or self.f_tag.value()))
        self.reload()

    def clear_filters(self) -> None:
        for p in (self.f_score, self.f_city, self.f_tag):
            p.set_value([], emit=False)
            p._refresh_label()
        self._filters_changed()

    # ---- data ----
    def reload(self) -> None:
        f = self.current_filters()
        counts = kanban.column_counts(self.ctx.repo, f)
        total = sum(counts.values())
        base_total = kanban.column_counts(self.ctx.repo, {k: v for k, v in f.items() if k == "project_id"})
        self.stack.setCurrentWidget(self.board if sum(base_total.values()) else self.empty)
        for p, col in self.columns.items():
            col.model.reload(f)
        self.total_lbl.setText(f"{total:,} lead{'s' if total != 1 else ''}" if total else "")
        self.reload_campaigns()
        self._loaded = True

    def reload_campaigns(self) -> None:
        while self.strip_row.count():
            it = self.strip_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        pid = self.project_id()
        sums = kanban.campaign_summaries(self.ctx.repo, pid)
        if not sums:
            note = QFrame()
            note.setProperty("card", "flat")
            nl = QHBoxLayout(note)
            nl.setContentsMargins(16, 12, 16, 12)
            nl.addWidget(label("No campaigns yet. Name a campaign when you add leads to the outreach queue and it "
                               "shows up here with its progress.", "muted", wrap=True), 1)
            b = button("Go to Leads", "users", None, "sm")
            b.clicked.connect(lambda: self.ctx.navigate("leads"))
            nl.addWidget(b)
            self.strip_row.addWidget(note, 1)
        else:
            for s in sums:
                self.strip_row.addWidget(CampaignCard(s, self.open_campaign))
            self.strip_row.addStretch(1)
        self.campaign_count = len(sums)

    def open_campaign(self, cid: int, channel: str) -> None:
        self.ctx.navigate("outreach", channel=channel, campaign_id=cid)

    def open_lead(self, lead_id: int) -> None:
        self.ctx.navigate("leads", action="open", id=lead_id)

    # ---- drag & drop ----
    def on_dropped(self, ids: list[int], src: str, target: str) -> None:
        """Move cards. Synchronous on purpose: one small transaction, and the card should land instantly."""
        try:
            prev = kanban.move_leads(self.ctx.repo, ids, target)
        except ValueError as exc:
            self.ctx.toast(str(exc), "danger")
            return
        if not prev:
            return
        moved = set(prev)
        sources = set(prev.values())
        self._suppress = True
        try:
            for s in sources:
                self.columns[s].model.remove_ids({i for i, p in prev.items() if p == s})
            self.columns[target].model.reload()
            self.columns[target].view.scrollToTop()
            self.ctx.leadsChanged.emit()
        finally:
            self._suppress = False
        n = len(moved)
        self.ctx.toast(f"{n} lead{'s' if n != 1 else ''} moved to {target}", "success",
                       action=("Undo", lambda p=prev: self.undo(p)))

    def undo(self, prev: dict[int, str]) -> None:
        kanban.undo_move(self.ctx.repo, prev)
        self._suppress = True
        try:
            self.reload()
            self.ctx.leadsChanged.emit()
        finally:
            self._suppress = False

    def _external_change(self) -> None:
        if self._suppress:
            return
        if self.isVisible():
            self.reload()
        else:
            self._loaded = False

    def _queue_changed(self) -> None:
        if self.isVisible():
            self.reload_campaigns()

    def on_show(self) -> None:
        self.reload()

    def on_navigate(self, payload: dict[str, Any]) -> None:
        if payload.get("refresh"):
            self.reload()


def create(ctx) -> CampaignsPage:
    from ..widgets.plan_widgets import FeatureGate

    return FeatureGate(ctx, "campaigns", CampaignsPage(ctx))


registry.register_page("campaigns", "Campaigns", "kanban", create, 50)
