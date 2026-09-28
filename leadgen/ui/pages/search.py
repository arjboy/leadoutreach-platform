"""Search page: configure and run the Google Maps scraper on a worker thread."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit,
    QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from ... import workers
from ...db.repo import SCORES
from .. import fmt, icons, project_actions as pa, theme
from ..widgets import Badge, Card, EmptyState, ProgressRing, TagInput, button, divider, label
from ..widgets.plan_widgets import UsageChip
from ..widgets.project import ProjectSelector
from .base import Page

NICHE_SUGGESTIONS = ["Dentist", "Salon", "Gym", "Cafe", "Restaurant", "Bakery", "Physiotherapist", "Architect",
                     "Boutique", "Yoga studio", "Pet clinic", "Car detailing", "Florist", "Photographer",
                     "Interior designer", "Chartered accountant", "Coaching centre", "Clinic", "Spa", "Tattoo studio"]
_QRE = re.compile(r"Query (\d+)/(\d+)")


def estimate(n_niches: int, n_cities: int, max_per_query: int | None, delay=(2.0, 4.0)) -> tuple[int, int]:
    """(queries, estimated minutes). Assumes ~20 results when uncapped, avg delay + ~2.5 s page work."""
    q = n_niches * n_cities
    per = max_per_query or 20
    secs = q * (12 + per * ((delay[0] + delay[1]) / 2 + 2.5))
    return q, max(1, round(secs / 60)) if q else 0


class _Counter(QWidget):
    def __init__(self, title: str, role: str) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.value = label("0", "h1")
        self.value.setFont(theme.tabular(theme.font("h1")))
        lay.addWidget(self.value)
        row = QHBoxLayout()
        row.setSpacing(6)
        dot = QLabel()
        dot.setFixedSize(8, 8)

        def paint(*_):
            dot.setStyleSheet(f"background: {theme.hex_(role)}; border-radius: 4px;")
        paint()
        theme.on_change(paint, dot)
        row.addWidget(dot)
        row.addWidget(label(title, "small"))
        row.addStretch(1)
        lay.addLayout(row)

    def set(self, n: int) -> None:
        self.value.setText(f"{n:,}")


class SearchPage(Page):
    key = "search"

    def __init__(self, ctx) -> None:
        super().__init__(ctx, "Find leads", "Search Google Maps for businesses by niche and city. New leads are saved "
                         "as they are found.", scroll=True)
        self.worker: workers.ScrapeWorker | None = None
        self.stats = {"found": 0, "new": 0, "duplicates": 0, "skipped": 0}
        self.usage = UsageChip(ctx, ("leads_per_day", "searches_per_day", "leads_per_month"))   # plan meters
        self.header_actions.addWidget(self.usage)
        self._engine_ok, self._engine_err = workers.scraper_available()

        grid = QHBoxLayout()
        grid.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(16)
        right = QVBoxLayout()
        right.setSpacing(16)
        grid.addLayout(left, 5)
        grid.addLayout(right, 6)
        self.body.addLayout(grid)

        # --- form -----------------------------------------------------------------
        form = Card("What to search", "Every niche is searched in every city.")
        if not self._engine_ok:
            note = QFrame()
            note.setProperty("notice", "warning")
            nl = QHBoxLayout(note)
            nl.setContentsMargins(12, 10, 12, 10)
            ic = QLabel()
            ic.setPixmap(icons.pixmap("alert", "warning", 16))
            nl.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
            nl.addWidget(label("The search engine isn't installed in this build, so searches can't run yet. "
                               "Everything else works.", None, wrap=True), 1)
            form.add(note)
        target_row = QHBoxLayout()
        target_row.setSpacing(10)
        target_row.addWidget(label("Saving to", "small"))
        self.target = ProjectSelector(ctx)
        self.target.changed.connect(self._target_changed)
        target_row.addWidget(self.target)
        self.target_hint = label("", "faint", wrap=True)
        target_row.addWidget(self.target_hint, 1)
        form.add(target_row)
        form.add(label("Niches", "caption"))
        self.niches = TagInput("e.g. Dentist, Salon, Gym", NICHE_SUGGESTIONS)
        form.add(self.niches)
        form.add(label("Cities", "caption"))
        self.cities = TagInput("e.g. Pune, Jaipur")
        try:
            self.cities.set_suggestions(ctx.repo.distinct_values("city"))
        except Exception:
            pass
        form.add(self.cities)
        opts = QGridLayout()
        opts.setHorizontalSpacing(12)
        opts.setVerticalSpacing(6)
        opts.addWidget(label("Results per search", "caption"), 0, 0)
        opts.addWidget(label("Minimum rating", "caption"), 0, 1)
        self.max_per = QSpinBox()
        self.max_per.setRange(0, 500)
        self.max_per.setSpecialValueText("All results")
        self.max_per.setValue(int(ctx.setting("search.max_per_query", "40") or 40))
        self.min_rating = QDoubleSpinBox()
        self.min_rating.setRange(0.0, 5.0)
        self.min_rating.setDecimals(1)
        self.min_rating.setSingleStep(0.1)
        self.min_rating.setSpecialValueText("Any rating")
        opts.addWidget(self.max_per, 1, 0)
        opts.addWidget(self.min_rating, 1, 1)
        form.add(opts)
        self.headless = QCheckBox("Run Chrome in the background")
        self.headless.setChecked(ctx.setting("search.headless", "1") == "1")
        self.headless.setToolTip("Turn off to watch the browser while it searches.")
        self.skip_no_phone = QCheckBox("Skip businesses without a phone number")
        self.skip_no_phone.setChecked(ctx.setting("search.skip_no_phone", "1") == "1")
        form.add(self.headless)
        form.add(self.skip_no_phone)
        form.add(divider())
        est = QHBoxLayout()
        est.setSpacing(12)
        self.est_icon = QLabel()
        self.est_icon.setFixedSize(32, 32)
        self.est_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        est.addWidget(self.est_icon)
        ecol = QVBoxLayout()
        ecol.setSpacing(1)
        self.est_title = label("", None)
        self.est_title.setStyleSheet("font-weight: 600;")
        self.est_sub = label("", "small", wrap=True)
        ecol.addWidget(self.est_title)
        ecol.addWidget(self.est_sub)
        est.addLayout(ecol, 1)
        form.add(est)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.run_btn = button("Start search", "play", "primary", "lg")
        self.run_btn.clicked.connect(self.start)
        self.pause_btn = button("Pause", "pause", size="lg")
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.cancel_btn = button("Cancel", "stop", "ghost", "lg")
        self.cancel_btn.clicked.connect(self.cancel)
        btns.addWidget(self.run_btn, 1)
        btns.addWidget(self.pause_btn)
        btns.addWidget(self.cancel_btn)
        form.add(btns)
        left.addWidget(form)

        # history
        self.hist_card = Card("Recent searches")
        self.hist = QListWidget()
        self.hist.setMinimumHeight(120)
        self.hist.setMaximumHeight(320)
        self.hist.itemDoubleClicked.connect(self._reuse)
        self.hist.setToolTip("Double-click to search again")
        self.hist.setSpacing(1)
        self.hist_empty = label("Searches you run show up here with how many new leads each one found.", "faint",
                                wrap=True)
        self.hist_card.add(self.hist_empty)
        self.hist_card.add(self.hist)
        left.addWidget(self.hist_card)
        left.addStretch(1)

        # --- progress -------------------------------------------------------------
        self.prog_card = Card("Progress")
        self.state_badge = Badge("Idle", role="neutral")
        self.prog_card.add_action(self.state_badge)
        prow = QHBoxLayout()
        prow.setSpacing(24)
        self.ring = ProgressRing(128, 10)
        prow.addWidget(self.ring)
        cgrid = QGridLayout()
        cgrid.setHorizontalSpacing(28)
        cgrid.setVerticalSpacing(14)
        self.c_found = _Counter("Found", "info")
        self.c_new = _Counter("New leads", "success")
        self.c_dup = _Counter("Already saved", "neutral")
        self.c_skip = _Counter("Skipped", "warning")
        cgrid.addWidget(self.c_found, 0, 0)
        cgrid.addWidget(self.c_new, 0, 1)
        cgrid.addWidget(self.c_dup, 1, 0)
        cgrid.addWidget(self.c_skip, 1, 1)
        prow.addLayout(cgrid, 1)
        self.prog_card.add(prow)
        self.phase = label("Add at least one niche and one city to start.", "small", wrap=True)
        self.prog_card.add(self.phase)
        right.addWidget(self.prog_card)

        # live feed
        self.feed_card = Card("Live results", "New leads appear here the moment they are saved.")
        self.feed_stack = QStackedWidget()
        self.feed = QListWidget()
        self.feed.setMinimumHeight(220)
        self.feed.itemDoubleClicked.connect(self._open_lead)
        self.feed_stack.addWidget(EmptyState("Nothing found yet", "Start a search and results stream in here.",
                                             kind="search", compact=True))
        self.feed_stack.addWidget(self.feed)
        self.feed_card.add(self.feed_stack, 1)
        right.addWidget(self.feed_card, 1)

        # log
        self.log_card = Card("Activity log")
        self.log_toggle = button("Show", "chevron-down", "ghost", "sm")
        self.log_toggle.clicked.connect(self.toggle_log)
        self.log_card.add_action(self.log_toggle)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setFont(theme.font("mono"))
        self.log.setMinimumHeight(160)
        self.log.hide()
        self.log_card.add(self.log)
        right.addWidget(self.log_card)

        for w in (self.niches, self.cities):
            w.changed.connect(lambda *_: self._update_estimate())
        self.max_per.valueChanged.connect(lambda *_: self._update_estimate())
        theme.on_change(lambda *_: self._restyle(), self)
        self._restyle()
        ctx.activeProjectChanged.connect(self._on_active_project)
        ctx.projectsChanged.connect(self._revalidate_target)
        self._init_target()
        self._set_state("idle")
        self._update_estimate()
        self.load_history()

    # ---- project target ----------------------------------------------------------
    def _init_target(self) -> None:
        active = self.ctx.active_project_id
        if active is None:
            try:
                last = int(self.ctx.setting("search.project_id", "") or 0)
            except ValueError:
                last = 0
            projects = [p["id"] for p in self.ctx.repo.list_projects()]
            active = last if last in projects else (projects[0] if projects else None)
        self.target.set_project(active)
        self._update_target_hint()

    def _update_target_hint(self) -> None:
        none = self.target.project_id is None
        self.target_hint.setWordWrap(none)
        self.target_hint.setText("No project yet. You will be asked to create one when you start." if none
                                 else "New leads go here.")

    def _target_changed(self, _pid) -> None:
        self._update_target_hint()
        if self.worker is None:
            self.load_history()

    def _on_active_project(self, pid) -> None:
        if self.worker is None and pid is not None:
            self.target.set_project(pid)
            self._update_target_hint()
            self.load_history()

    def _revalidate_target(self) -> None:
        if self.worker is not None:
            return
        cur = self.target.project_id
        row = self.ctx.repo.get_project(cur) if cur is not None else None
        if row is None or row["status"] != "active":
            self._init_target()
            self.load_history()
        else:
            self.target.set_project(cur)   # picks up a rename or recolour

    def _ensure_project(self) -> int | None:
        """The project this search saves into. Prompts to create one on a fresh install."""
        pid = self.target.project_id
        if pid is not None:
            return pid
        pid = pa.new_project(self.ctx, self.window(), activate=True)
        if pid is not None:
            self.target.set_project(pid)
            self._update_target_hint()
        return pid

    # ---- look ------------------------------------------------------------------
    def _restyle(self) -> None:
        pal = theme.palette()
        self.log.setStyleSheet(f"QPlainTextEdit {{ background: {pal['surface_alt']}; color: {pal['text_muted']};"
                               f"border: 1px solid {pal['divider']}; border-radius: 8px; padding: 10px 12px; }}")
        self.est_icon.setPixmap(icons.pixmap("clock", "accent_text", 16))
        self.est_icon.setStyleSheet(f"background: {pal['accent_soft']}; border-radius: 8px;")

    def toggle_log(self) -> None:
        vis = not self.log.isVisible()
        self.log.setVisible(vis)
        self.log_toggle.setText("Hide" if vis else "Show")
        icons.bind(self.log_toggle, "chevron-up" if vis else "chevron-down", "text", 14, active="text")

    # ---- form ------------------------------------------------------------------
    def _update_estimate(self) -> None:
        n, c = len(self.niches.tags()), len(self.cities.tags())
        q, mins = estimate(n, c, self.max_per.value() or None)
        if not q:
            self.est_title.setText("Nothing to search yet")
            self.est_sub.setText("Add at least one niche and one city.")
        else:
            per = self.max_per.value()
            self.est_title.setText(f"{q} search{'es' if q != 1 else ''}, about {mins} min")
            self.est_sub.setText(f"Up to {q * per:,} places checked. Leads you already have are skipped." if per else
                                 "All results for each search. Leads you already have are skipped.")
        self.run_btn.setEnabled(bool(q) and self._engine_ok and self.worker is None)

    def load_history(self) -> None:
        self.hist.clear()
        rows = self.ctx.repo.list_searches(20, project_id=self.target.project_id)
        self.hist_empty.setVisible(not rows)
        self.hist.setVisible(bool(rows))
        for r in rows:
            it = QListWidgetItem()
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(6, 6, 6, 6)
            lay.setSpacing(10)
            col = QVBoxLayout()
            col.setSpacing(1)
            t = label(f"{r['niche']} in {r['city']}", None)
            t.setStyleSheet("font-weight: 500;")
            col.addWidget(t)
            col.addWidget(label(f"{fmt.ago(r['started_at'])}, {r['found']:,} found", "faint"))
            lay.addLayout(col, 1)
            role = {"done": "success", "running": "info", "cancelled": "neutral", "blocked": "danger",
                    "error": "danger"}.get(r["status"], "neutral")
            lay.addWidget(Badge(f"{r['new_count']:,} new" if r["status"] == "done" else r["status"].capitalize(),
                                role=role))
            it.setSizeHint(w.sizeHint())
            it.setData(Qt.ItemDataRole.UserRole, (r["niche"], r["city"]))
            self.hist.addItem(it)
            self.hist.setItemWidget(it, w)

    def _reuse(self, it: QListWidgetItem) -> None:
        niche, city = it.data(Qt.ItemDataRole.UserRole)
        self.niches.add(niche)
        self.cities.add(city)

    # ---- run control -------------------------------------------------------------
    def _set_state(self, st: str) -> None:
        self.state = st
        running = st in ("running", "paused")
        labels = {"idle": ("Idle", "neutral"), "running": ("Running", "info"), "paused": ("Paused", "warning"),
                  "done": ("Finished", "success"), "cancelled": ("Cancelled", "neutral"), "error": ("Stopped", "danger")}
        text, role = labels.get(st, ("Idle", "neutral"))
        self.state_badge.set(text, role=role)
        self.pause_btn.setVisible(running)
        self.cancel_btn.setVisible(running)
        self.run_btn.setVisible(not running)
        for w in (self.niches, self.cities, self.max_per, self.min_rating, self.headless, self.skip_no_phone,
                  self.target):
            w.setEnabled(not running)
        if st == "paused":
            self.pause_btn.setText("Resume")
            icons.bind(self.pause_btn, "play", "text", 16)
        else:
            self.pause_btn.setText("Pause")
            icons.bind(self.pause_btn, "pause", "text", 16)
        self._update_estimate()

    def start(self, scraper_factory=None) -> bool:
        # QAbstractButton.clicked passes its `checked` bool as the first argument
        if not callable(scraper_factory):
            scraper_factory = None
        niches, cities = self.niches.tags(), self.cities.tags()
        if not niches or not cities or self.worker is not None:
            return False
        blocked = self._plan_block()
        if blocked:                                   # the plan's searches / new-leads allowance is used up
            self._show_limit(blocked)
            return False
        if not self._engine_ok and scraper_factory is None:
            self.ctx.toast("The search engine isn't installed in this build.", "warning")
            return False
        project_id = self._ensure_project()
        if project_id is None:
            return False
        self._run_project = project_id
        self.ctx.set_setting("search.project_id", project_id)
        self.ctx.set_setting("search.max_per_query", self.max_per.value())
        self.ctx.set_setting("search.headless", int(self.headless.isChecked()))
        self.ctx.set_setting("search.skip_no_phone", int(self.skip_no_phone.isChecked()))
        try:
            thr = float(self.ctx.setting("score_threshold", "4.0") or 4.0)
        except ValueError:
            thr = 4.0
        self.stats = {"found": 0, "new": 0, "duplicates": 0, "skipped": 0}
        self._n_queries = len(niches) * len(cities)
        for c in (self.c_found, self.c_new, self.c_dup, self.c_skip):
            c.set(0)
        self.feed.clear()
        self.feed_stack.setCurrentIndex(0)
        self.log.clear()
        self.ring.set_value(None, "Starting")
        self.phase.setText("Opening Chrome…")
        w = workers.ScrapeWorker(
            self.ctx.repo, niches, cities, headless=self.headless.isChecked(),
            max_per_query=self.max_per.value() or None,
            min_rating=self.min_rating.value() or None, skip_no_phone=self.skip_no_phone.isChecked(),
            default_cc=self.ctx.country_code, score_threshold=thr, scraper_factory=scraper_factory,
            project_id=project_id)
        w.log.connect(self._on_log)
        w.progress.connect(self._on_progress)
        w.lead.connect(self._on_lead)
        w.result.connect(self._on_result)
        w.error.connect(self._on_error)
        w.finished.connect(self._on_finished)
        self.worker = w
        self._set_state("running")
        self._append_log(f"Started {self._n_queries} search{'es' if self._n_queries != 1 else ''}")
        w.start()
        return True

    def _plan_block(self) -> str | None:
        """Name of the exhausted plan limit that stops a new search from starting, else None."""
        try:
            m = self.ctx.plan.meter()
            ent = self.ctx.plan.ent()
            return m.reached("searches", ent) or m.reached("leads_added", ent)
        except Exception:  # noqa: BLE001
            return None

    def _show_limit(self, name: str) -> None:
        msg = self.ctx.plan.meter().message(name, self.ctx.plan.ent())
        self.phase.setText(msg)
        self.ctx.toast(msg, "warning", timeout=9000)
        self.usage.refresh()

    def toggle_pause(self) -> None:
        if self.worker is None:
            return
        if self.state == "paused":
            self.worker.resume()
            self._set_state("running")
            self._append_log("Resumed")
        else:
            self.worker.pause()
            self._set_state("paused")
            self._append_log("Paused. The current page finishes first.")

    def cancel(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.phase.setText("Stopping after the current page…")
            self._append_log("Cancelling…")

    # ---- worker signals ------------------------------------------------------------
    def _append_log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log.appendPlainText(f"{ts}  {msg}")
        self.log.moveCursor(QTextCursor.MoveOperation.End)

    def _on_log(self, msg: str) -> None:
        for line in str(msg).splitlines() or [""]:
            self._append_log(line)

    def _on_progress(self, done: int, total: int, phase: str) -> None:
        m = _QRE.search(phase or "")
        qi, qn = (int(m.group(1)), int(m.group(2))) if m else (1, max(1, getattr(self, "_n_queries", 1)))
        inner = (done / total) if total else 0.0
        overall = ((qi - 1) + inner) / max(1, qn)
        pretty = re.sub(r"^Query \d+/\d+:\s*", "", phase or "")
        self.ring.set_value(overall if (total or qi > 1) else None, f"Search {qi} of {qn}")
        self.phase.setText(pretty)

    def _on_lead(self, lead_id: int, name: str, is_new: bool) -> None:
        self.stats["found"] += 1
        self.stats["new" if is_new else "duplicates"] += 1
        self.c_found.set(self.stats["found"])
        self.c_new.set(self.stats["new"])
        self.c_dup.set(self.stats["duplicates"])
        self.feed_stack.setCurrentIndex(1)
        lead = self.ctx.repo.get_lead(lead_id)
        it = QListWidgetItem()
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(6, 5, 6, 5)
        lay.setSpacing(10)
        col = QVBoxLayout()
        col.setSpacing(1)
        t = label(name, None)
        t.setStyleSheet("font-weight: 500;")
        col.addWidget(t)
        sub = []
        if lead is not None:
            if lead["rating"] is not None:
                sub.append(f"★ {lead['rating']:.1f}")
            sub.append(lead["city"] or "")
            sub.append("no website" if not (lead["website"] or "").strip() else fmt.domain(lead["website"]))
        col.addWidget(label("   ".join(s for s in sub if s), "faint"))
        lay.addLayout(col, 1)
        if lead is not None and lead["score"] in SCORES:
            lay.addWidget(Badge(lead["score"], "score"))
        lay.addWidget(Badge("New" if is_new else "Already saved", role="success" if is_new else "neutral", dot=False))
        it.setSizeHint(w.sizeHint())
        it.setData(Qt.ItemDataRole.UserRole, lead_id)
        self.feed.insertItem(0, it)
        self.feed.setItemWidget(it, w)
        while self.feed.count() > 300:
            self.feed.takeItem(self.feed.count() - 1)
        if is_new:
            self.ctx.leadsChanged.emit()

    def _open_lead(self, it: QListWidgetItem) -> None:
        self.ctx.navigate("leads", action="open", id=it.data(Qt.ItemDataRole.UserRole))

    def _on_result(self, res: Any) -> None:
        res = res if isinstance(res, dict) else {}
        for k in ("found", "new", "duplicates", "skipped"):
            if k in res:
                self.stats[k] = int(res[k] or 0)
        self.c_found.set(self.stats["found"])
        self.c_new.set(self.stats["new"])
        self.c_dup.set(self.stats["duplicates"])
        self.c_skip.set(self.stats["skipped"])
        if res.get("error"):
            self._set_state("error")
            self.phase.setText(str(res["error"]))
            self.ctx.toast(str(res["error"]), "danger", timeout=9000)
        elif res.get("limit_reached"):
            self._set_state("done")
            self.ring.set_value(1.0, "Limit reached")
            msg = str(res.get("limit_message") or "")
            self.phase.setText(msg)
            self.ctx.toast(msg, "warning", timeout=10000)
            self.usage.refresh()
            self.ctx.projects_changed()
        elif res.get("cancelled"):
            self._set_state("cancelled")
            self.phase.setText(f"Cancelled. {self.stats['new']:,} new leads were saved before stopping.")
            self.ctx.toast("Search cancelled", "info")
        else:
            self._set_state("done")
            self.ring.set_value(1.0, "Done")
            n = self.stats["new"]
            self.phase.setText(f"Finished {res.get('queries', 0)} searches. {n:,} new leads saved.")
            pid = getattr(self, "_run_project", None)
            self.ctx.toast(f"Search finished: {n:,} new lead{'s' if n != 1 else ''}", "success",
                           action=("View leads", lambda: pa.open_project(self.ctx, pid) if pid else
                                   self.ctx.navigate("leads")) if n else None, timeout=8000)
            self.ctx.projects_changed()

    def _on_error(self, msg: str) -> None:
        self._set_state("error")
        self.phase.setText(msg)
        self.ctx.toast(f"Search stopped: {msg}", "danger", timeout=9000)

    def _on_finished(self) -> None:
        w, self.worker = self.worker, None
        if w is not None:
            w.deleteLater()
        if self.state in ("running", "paused"):
            self._set_state("done")
        else:
            self._update_estimate()
        if self.ring.value() is None:
            self.ring.set_value(0.0, "")
        self.load_history()
        self.ctx.leadsChanged.emit()

    def on_show(self) -> None:
        if self.worker is None:
            self.load_history()


def create(ctx) -> SearchPage:
    return SearchPage(ctx)
