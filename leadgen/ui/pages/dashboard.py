"""Dashboard: KPIs, leads over time, pipeline, top cities, activity, quick actions."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget

from .. import fmt, icons, theme
from ..widgets.base import ElidedLabel, LayoutButton
from ..widgets.plan_widgets import TodayCard, lock_widget
from ..widgets.project import ALL_PROJECTS
from ..widgets import (
    AreaChart, BarList, Card, EmptyState, FunnelChart, Segmented, Skeleton, StatCard, button, label,
)
from .base import Page

PIPE_ORDER = ("New", "Contacted", "Replied", "Won", "Lost")


# ---------------------------------------------------------------------------
# Data (runs on a worker thread; read-only SQL on that thread's own connection)
# ---------------------------------------------------------------------------
def _series(conn, where: str, days: int, params: tuple = (), pid: int | None = None) -> list[int]:
    proj, pp = (" AND project_id = ?", (int(pid),)) if pid is not None else ("", ())
    rows = conn.execute(
        f"SELECT substr(created_at,1,10) d, COUNT(*) n FROM leads WHERE created_at >= date('now', ?) "
        f"{('AND ' + where) if where else ''}{proj} GROUP BY d", (f"-{days - 1} days", *params, *pp)).fetchall()
    m = {r[0]: r[1] for r in rows}
    today = datetime.utcnow().date()
    return [m.get((today - timedelta(days=days - 1 - i)).isoformat(), 0) for i in range(days)]


def dashboard_data(repo, project_id: int | None = None) -> dict[str, Any]:
    """Everything the dashboard shows, scoped to ``project_id`` (None = all projects)."""
    pid = None if project_id is None else int(project_id)
    st = repo.stats(pid)
    conn = repo.db.conn()
    pa = " AND {t}project_id = ?" if pid is not None else ""   # appended to a WHERE that already exists
    pp = (pid,) if pid is not None else ()

    def one(sql: str, *p) -> Any:
        return conn.execute(sql.replace("{P}", pa.format(t="")), (*p, *pp)).fetchone()[0]

    total = st["total"]
    new_prev = one("SELECT COUNT(*) FROM leads WHERE created_at >= datetime('now','-14 days') "
                   "AND created_at < datetime('now','-7 days'){P}")
    high = st["by_score"].get("High", 0)
    high_7 = one("SELECT COUNT(*) FROM leads WHERE score='High' AND created_at >= datetime('now','-7 days'){P}")
    high_prev = one("SELECT COUNT(*) FROM leads WHERE score='High' AND created_at >= datetime('now','-14 days') "
                    "AND created_at < datetime('now','-7 days'){P}")
    replied = st["by_pipeline"].get("Replied", 0) + st["by_pipeline"].get("Won", 0)
    rep_7 = one("SELECT COUNT(*) FROM leads WHERE pipeline IN ('Replied','Won') "
                "AND updated_at >= datetime('now','-7 days'){P}")
    rep_prev = one("SELECT COUNT(*) FROM leads WHERE pipeline IN ('Replied','Won') "
                   "AND updated_at >= datetime('now','-14 days') AND updated_at < datetime('now','-7 days'){P}")
    daily_new = _series(conn, "", 14, pid=pid)
    base = total - sum(daily_new)
    cum, acc = [], base
    for v in daily_new:
        acc += v
        cum.append(acc)
    # leads-over-time in three granularities
    today = datetime.utcnow().date()
    d30 = _series(conn, "", 30, pid=pid)
    over = {
        "30d": [((today - timedelta(days=29 - i)).strftime("%d %b").lstrip("0"), v) for i, v in enumerate(d30)],
    }
    d91 = _series(conn, "", 91, pid=pid)
    weeks = []
    for w in range(13):
        start = today - timedelta(days=90 - w * 7)
        weeks.append((start.strftime("%d %b").lstrip("0"), sum(d91[w * 7:(w + 1) * 7])))
    over["90d"] = weeks
    rows = conn.execute("SELECT substr(created_at,1,7) m, COUNT(*) n FROM leads "
                        f"WHERE created_at >= date('now','start of month','-11 months'){pa.format(t='')} GROUP BY m",
                        pp).fetchall()
    mm = {r[0]: r[1] for r in rows}
    months = []
    y, m = today.year, today.month
    for k in range(11, -1, -1):
        yy, mo = (y, m - k) if m - k > 0 else (y - 1, m - k + 12)
        months.append((date(yy, mo, 1).strftime("%b %y"), mm.get(f"{yy:04d}-{mo:02d}", 0)))
    over["12m"] = months
    # activity feed: explicit activity + searches + import batches
    feed: list[dict[str, Any]] = []
    for r in conn.execute("SELECT a.ts, a.kind, a.detail, l.name FROM activity a JOIN leads l ON l.id=a.lead_id "
                          f"WHERE 1=1{pa.format(t='l.')} ORDER BY a.ts DESC LIMIT 8", pp):
        feed.append({"ts": r[0], "icon": "activity", "role": "info",
                     "text": f"{r[3] or 'A lead'}: {r[2] or r[1]}"})
    for r in conn.execute("SELECT started_at, niche, city, new_count, found, status FROM searches "
                          f"WHERE 1=1{pa.format(t='')} ORDER BY id DESC LIMIT 6", pp):
        feed.append({"ts": r[0], "icon": "search", "role": "accent",
                     "text": f"Searched {r[1]} in {r[2]}: {r[3]} new of {r[4]} found"})
    for r in conn.execute("SELECT substr(created_at,1,10) d, source, COUNT(*) n, MAX(created_at) t FROM leads "
                          f"WHERE 1=1{pa.format(t='')} GROUP BY d, source ORDER BY d DESC LIMIT 8", pp):
        src = {"maps": "Google Maps", "csv": "a CSV import", "xlsx": "an Excel import"}.get(r[1] or "", r[1] or "manual entry")
        feed.append({"ts": r[3], "icon": "users", "role": "success",
                     "text": f"{r[2]:,} lead{'s' if r[2] != 1 else ''} added from {src}"})
    feed.sort(key=lambda f: f["ts"] or "", reverse=True)
    return {
        "project_id": pid,
        "total": total, "new_7d": st["new_7d"], "new_prev": new_prev, "high": high, "high_7": high_7,
        "high_prev": high_prev, "replied": replied, "rep_7": rep_7, "rep_prev": rep_prev,
        "spark_total": cum, "spark_new": daily_new,
        "spark_high": _series(conn, "score = 'High'", 14, pid=pid),
        "by_pipeline": st["by_pipeline"], "top_cities": st["top_cities"][:5], "over": over, "feed": feed[:7],
        "suppressed": conn.execute("SELECT COUNT(*) FROM suppression").fetchone()[0],
    }


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
class _ActionRow(LayoutButton):
    def __init__(self, icon: str, title: str, sub: str) -> None:
        super().__init__(56)
        self.setProperty("variant", "ghost")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(12)
        ic = QLabel()
        ic.setFixedSize(32, 32)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)

        def paint(*_):
            ic.setPixmap(icons.pixmap(icon, "text_muted", 16))
            ic.setStyleSheet(f"background: {theme.hex_('surface_alt')}; border: 1px solid {theme.hex_('border')};"
                             f"border-radius: 8px;")
        paint()
        theme.on_change(paint, ic)
        lay.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(1)
        t = ElidedLabel(title)
        t.setStyleSheet("font-weight: 500;")
        col.addWidget(t)
        col.addWidget(ElidedLabel(sub, "faint"))
        lay.addLayout(col, 1)
        arrow = QLabel()
        arrow.setPixmap(icons.pixmap("chevron-right", "text_faint", 14))
        theme.on_change(lambda *_: arrow.setPixmap(icons.pixmap("chevron-right", "text_faint", 14)), arrow)
        lay.addWidget(arrow)


class _FeedRow(QWidget):
    def __init__(self, item: dict[str, Any]) -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(12)
        dot = QLabel()
        dot.setFixedSize(28, 28)
        dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        role = item["role"]

        def paint(*_):
            dot.setPixmap(icons.pixmap(item["icon"], theme.fg_role(role), 14))
            dot.setStyleSheet(f"background: {theme.hex_(theme.soft_role(role))}; border-radius: 14px;")
        paint()
        theme.on_change(paint, dot)
        lay.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label(item["text"], None, wrap=True))
        col.addWidget(label(fmt.ago(item["ts"]), "faint"))
        lay.addLayout(col, 1)


class DashboardPage(Page):
    key = "dashboard"

    def __init__(self, ctx) -> None:
        super().__init__(ctx, "Dashboard", "", scroll=True)
        self._data: dict[str, Any] | None = None
        self._loading = False
        self._dirty = True
        imp = button("Import", "upload")
        imp.clicked.connect(lambda: ctx.navigate("leads", action="import"))
        find = button("Find leads", "search", "primary")
        find.clicked.connect(lambda: ctx.navigate("search"))
        self.header_actions.addWidget(imp)
        self.header_actions.addWidget(find)
        self.header_buttons = (imp, find)
        lock_widget(ctx, imp, "import")

        self.views = QStackedWidget()
        self.body.addWidget(self.views, 1)
        self.views.addWidget(self._build_loading())
        self.content = self._build_content()
        self.views.addWidget(self.content)
        self.empty = EmptyState(
            "Find your first leads",
            "Search Google Maps for businesses in any city. Each lead arrives with a phone number, rating and a "
            "priority score, ready for outreach.",
            kind="map", action=("Find leads", lambda: ctx.navigate("search")),
            secondary=("Import a spreadsheet", lambda: ctx.navigate("leads", action="import")), action_icon="search")
        self.views.addWidget(self.empty)
        ctx.leadsChanged.connect(self._mark_dirty)
        ctx.projectsChanged.connect(self._mark_dirty)
        ctx.activeProjectChanged.connect(lambda *_: self._mark_dirty())
        self._sync_scope()
        self._greet()

    def _sync_scope(self) -> None:
        pr = self.ctx.active_project()
        name = pr["name"] if pr else None
        self._scope = name or ALL_PROJECTS
        self._greet()
        self.empty.title.setText(f"No leads in {name} yet" if name else "Find your first leads")

    def _greet(self) -> None:
        name = (self.ctx.setting("user_name", "") or "").split()
        h = datetime.now().hour
        part = "morning" if h < 12 else "afternoon" if h < 17 else "evening"
        self.title_label.setText(f"Good {part}, {name[0]}" if name else f"Good {part}")
        self.subtitle_label.setText(datetime.now().strftime("%A, %d %B").replace(" 0", " ")
                                    + f"  ·  {getattr(self, '_scope', ALL_PROJECTS)}")
        self.subtitle_label.show()

    def _build_loading(self) -> QWidget:
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(16)
        for i in range(4):
            c = Card(padding=18)
            c.add(Skeleton([0.4, 0.6, 0.3], bar_height=14))
            g.addWidget(c, 0, i)
        big = Card(padding=20)
        big.add(Skeleton([0.3, 1, 1, 1, 1, 0.8], bar_height=16, gap=18))
        g.addWidget(big, 1, 0, 1, 3)
        side = Card(padding=20)
        side.add(Skeleton([0.4, 0.9, 0.7, 0.5, 0.3], bar_height=16, gap=18))
        g.addWidget(side, 1, 3)
        g.setRowStretch(2, 1)
        return w

    def _build_content(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)
        g = QGridLayout()
        g.setSpacing(16)
        self.card_total = StatCard("Total leads", "users", "info")
        self.card_new = StatCard("New this week", "trending-up", "success")
        self.card_high = StatCard("High priority", "flame", "accent")
        self.card_replied = StatCard("Replied", "message", "violet")
        for i, c in enumerate((self.card_total, self.card_new, self.card_high, self.card_replied)):
            g.addWidget(c, 0, i)
        lay.addLayout(g)
        self.today = TodayCard(self.ctx)                      # what the plan allows per day, and how much is used
        lay.addWidget(self.today)

        row = QHBoxLayout()
        row.setSpacing(16)
        self.chart_card = Card("Leads added", "New leads per period")
        self.range = Segmented([("30d", "30 days"), ("90d", "90 days"), ("12m", "Year")], "30d")
        self.range.changed.connect(self._set_range)
        self.chart_card.add_action(self.range)
        self.chart = AreaChart()
        self.chart.setMinimumHeight(210)
        self.chart_card.add(self.chart, 1)
        row.addWidget(self.chart_card, 2)
        self.pipe_card = Card("Pipeline", "Where your leads stand")
        self.funnel = FunnelChart()
        self.pipe_card.add(self.funnel, 1)
        self.pipe_foot = label("", "faint", wrap=True)
        self.pipe_card.add(self.pipe_foot)
        row.addWidget(self.pipe_card, 1)
        lay.addLayout(row)

        row2 = QHBoxLayout()
        row2.setSpacing(16)
        self.cities_card = Card("Top cities", "By number of leads")
        self.cities = BarList()
        self.cities_card.add(self.cities)
        self.cities_card.body().addStretch(1)
        row2.addWidget(self.cities_card, 1)
        self.feed_card = Card("Recent activity")
        self.feed_box = QVBoxLayout()
        self.feed_box.setSpacing(6)
        self.feed_card.add(self.feed_box)
        self.feed_card.body().addStretch(1)
        row2.addWidget(self.feed_card, 1)
        qa = Card("Quick actions", spacing=2)
        for ic, t, s, fn in (
            ("search", "Find leads on Google Maps", "Search any niche in any city",
             lambda: self.ctx.navigate("search")),
            ("flame", "Review high-priority leads", "No website and a low rating",
             lambda: self.ctx.navigate("leads", filters={"score": ["High"]})),
            ("upload", "Import a spreadsheet", "CSV or Excel, duplicates skipped",
             lambda: self.ctx.navigate("leads", action="import")),
            ("download", "Export all leads", "Save as CSV or Excel",
             lambda: self.ctx.navigate("leads", action="export")),
        ):
            b = _ActionRow(ic, t, s)
            b.clicked.connect(fn)
            qa.add(b)
            if ic in ("upload", "download"):
                lock_widget(self.ctx, b, "import" if ic == "upload" else "export", icon=False)
        qa.body().addStretch(1)
        row2.addWidget(qa, 1)
        lay.addLayout(row2)
        from ..widgets.status_panel import CompactStatus
        self.msg_status = CompactStatus(self.ctx)
        lay.addWidget(self.msg_status)
        lay.addStretch(1)
        return w

    # ---- data --------------------------------------------------------------
    def _mark_dirty(self) -> None:
        self._dirty = True
        if self.isVisible():
            self.refresh()

    def on_show(self) -> None:
        self._greet()
        if hasattr(self, "msg_status"):
            self.msg_status.refresh_now()
        if self._dirty:
            self.refresh()

    def refresh(self) -> None:
        if self._loading:
            self._dirty = True   # scope changed mid-load: reload once this one lands
            return
        self._loading = True
        self._dirty = False
        self._sync_scope()
        pid = self.ctx.active_project_id
        if self._data is None or self._data.get("project_id") != pid:
            self.views.setCurrentIndex(0)
        self.ctx.run(dashboard_data, self.ctx.repo, pid, on_result=self._apply, on_error=self._failed)

    def _failed(self, msg: str) -> None:
        self._loading = False
        self.ctx.toast(f"Could not load the dashboard: {msg}", "danger")

    def _apply(self, d: dict[str, Any]) -> None:
        self._loading = False
        if self._dirty and self.isVisible():   # a newer scope is waiting; skip painting stale numbers
            self.refresh()
            return
        self._data = d
        if not d["total"]:
            self.views.setCurrentWidget(self.empty)
            for b in self.header_buttons:
                b.hide()
            return
        for b in self.header_buttons:
            b.show()
        self.views.setCurrentWidget(self.content)
        self.card_total.set(d["total"], fmt.pct_delta(d["total"], d["total"] - d["new_7d"]), d["spark_total"])
        self.card_new.set(d["new_7d"], fmt.pct_delta(d["new_7d"], d["new_prev"]), d["spark_new"])
        self.card_high.set(d["high"], None, d["spark_high"])
        pct = d["high"] * 100 / d["total"] if d["total"] else 0
        pct_s = "under 1%" if 0 < pct < 1 else f"{pct:.0f}%"
        self.card_high.delta.setText(f'<span style="color:{theme.hex_("text_faint")}">{pct_s} of all leads</span>')
        self.card_high.delta.show()
        self.card_replied.set(d["replied"], fmt.pct_delta(d["rep_7"], d["rep_prev"]) if d["rep_7"] else None, [])
        if not d["rep_7"]:
            self.card_replied.delta.setText(f'<span style="color:{theme.hex_("text_faint")}">'
                                            f'Replied or won, all time</span>')
            self.card_replied.delta.show()
        self._set_range(self.range.value() or "30d")
        rows = [(p, d["by_pipeline"].get(p, 0), theme.PIPELINE_ROLE[p]) for p in PIPE_ORDER]
        self.funnel.set_data(rows)
        contacted = sum(v for k, v in d["by_pipeline"].items() if k != "New")
        self.pipe_foot.setText(f"{contacted:,} of {d['total']:,} leads contacted so far" if contacted else
                               "No one contacted yet. Add leads to the outreach queue to get started.")
        self.cities.set_data(d["top_cities"])
        while self.feed_box.count():
            it = self.feed_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for item in d["feed"][:6]:
            self.feed_box.addWidget(_FeedRow(item))

    def _set_range(self, key: str) -> None:
        if self._data:
            self.chart.set_data(self._data["over"].get(key, []))

    def on_navigate(self, payload: dict[str, Any]) -> None:
        if payload.get("refresh"):
            self.refresh()


def create(ctx) -> DashboardPage:
    return DashboardPage(ctx)
