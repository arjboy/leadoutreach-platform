"""Messaging status panel (top of Outreach) and its compact twin for the Dashboard.

Everything comes from ``services.msg_stats`` (outreach_queue + accounts): Sent / Failed / Queued / Skipped /
Needs review for Today, This week and All time; filters by channel / account / campaign / project; success rate;
per-account cap usage; a sent-per-day mini chart; the last 10 failures with plain-language reasons and Retry / Review.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy,
                               QVBoxLayout, QWidget)

from ... import paths
from ...services import msg_stats, queue_view, sendlog
from .. import fmt, runtime, theme
from .badge import Badge
from .base import Card, Segmented, button, divider, label
from .runner_strip import CapBar

CHANNEL_NAME = {"whatsapp": "WhatsApp", "email": "Email"}
COLS = (("sent", "Sent", "success"), ("failed", "Failed", "danger"), ("queued", "Queued", "info"),
        ("skipped", "Skipped", "neutral"), ("needs_review", "Needs review", "warning"))
ROWS = (("today", "Today"), ("week", "This week"), ("all", "All time"))


class MiniBars(QWidget):
    """Sent per day (QPainter, no chart library): thin rounded bars, today highlighted, tooltip with the number."""

    def __init__(self) -> None:
        super().__init__()
        self._data: list[tuple[str, int]] = []
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(72)
        self.setMouseTracking(True)
        theme.on_change(lambda *_: self.update(), self)

    def set_data(self, data: list[tuple[str, int]]) -> None:
        self._data = list(data)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(220, 72)

    def _slot(self, x: float) -> int:
        n = len(self._data)
        return -1 if not n else min(n - 1, max(0, int(x / max(1.0, self.width()) * n)))

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        i = self._slot(e.position().x())
        if 0 <= i < len(self._data):
            d, n = self._data[i]
            try:
                label_ = datetime.fromisoformat(d).strftime("%a %d %b")
            except ValueError:
                label_ = d
            self.setToolTip(f"{label_}: {n} sent")
        super().mouseMoveEvent(e)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = len(self._data)
        r = QRectF(self.rect()).adjusted(0, 4, 0, -16)
        if n == 0:
            p.end()
            return
        mx = max(1, max(v for _, v in self._data))
        slot = r.width() / n
        bw = max(3.0, min(14.0, slot * 0.58))
        p.setPen(QPen(theme.c("divider"), 1))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        p.setPen(Qt.PenStyle.NoPen)
        for i, (day, v) in enumerate(self._data):
            h = 0 if v == 0 else max(3.0, (r.height() - 2) * v / mx)
            x = r.x() + i * slot + (slot - bw) / 2
            p.setBrush(theme.c("accent" if i == n - 1 else "success" if v else "border"))
            if v == 0:
                p.setBrush(theme.c("border"))
                h = 2.0
            p.drawRoundedRect(QRectF(x, r.bottom() - h, bw, h), 2, 2)
        p.setPen(theme.c("text_faint"))
        p.setFont(theme.font("small"))
        for i in (0, n // 2, n - 1):
            x = r.x() + i * slot
            try:
                t = datetime.fromisoformat(self._data[i][0]).strftime("%d %b").lstrip("0")
            except ValueError:
                t = self._data[i][0]
            cx = min(max(x + slot / 2, 22), self.width() - 22)
            p.drawText(QRectF(cx - 22, self.height() - 14, 44, 14), Qt.AlignmentFlag.AlignCenter, t)
        p.end()


class FailureRow(QFrame):
    """One recent failure / needs-review message with its plain-language reason and an action."""
    retry = Signal(int)
    review = Signal(int)

    def __init__(self, f: msg_stats.Failure) -> None:
        super().__init__()
        self.f = f
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(10)
        role = "warning" if f.status == "needs_review" else "danger"
        self.badge = Badge("Needs review" if f.status == "needs_review" else "Failed", role=role)
        lay.addWidget(self.badge)
        col = QVBoxLayout()
        col.setSpacing(1)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(f.name, "body_strong"))
        top.addWidget(label(f"{f.target}  ·  {CHANNEL_NAME.get(f.channel, f.channel)}  ·  {fmt.ago(f.when)}", "small"))
        top.addStretch(1)
        col.addLayout(top)
        txt = f.reason + (f"  {f.advice}" if f.advice else "")
        col.addWidget(label(txt, "small", wrap=True))
        lay.addLayout(col, 1)
        if f.status == "needs_review":
            b = button("Review", "eye", None, "sm")
            b.clicked.connect(lambda: self.review.emit(f.queue_id))
        else:
            b = button("Retry", "rotate-ccw", None, "sm")
            b.clicked.connect(lambda: self.retry.emit(f.queue_id))
        self.action = b
        lay.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)


class MessagingStatusPanel(Card):
    """The full panel. ``refresh_now()`` recomputes synchronously (cheap indexed SQL); a timer keeps it live."""
    changed = Signal()

    def __init__(self, ctx, compact: bool = False) -> None:
        super().__init__("Messaging status", None, padding=18, spacing=12)
        self.ctx = ctx
        self.compact = compact
        self.rt = runtime.of(ctx)
        self.filters = msg_stats.Filters()
        self.stats: msg_stats.MsgStats | None = None
        self._loading = False

        self.run_line = label("", "small")
        self.add_action(self.run_line)
        # ---- filters
        if not compact:
            frow = QHBoxLayout()
            frow.setSpacing(8)
            self.channel = Segmented([("all", "All channels"), ("whatsapp", "WhatsApp"), ("email", "Email")], "all")
            frow.addWidget(self.channel)
            self.account = QComboBox()
            self.campaign = QComboBox()
            self.project = QComboBox()
            for c in (self.account, self.campaign, self.project):
                c.setMinimumWidth(140)
                frow.addWidget(c)
            frow.addStretch(1)
            self.b_export = button("Export send log", "download", None, "sm")
            frow.addWidget(self.b_export)
            self.add(frow)
            self.channel.changed.connect(lambda _k: self._filters_changed(reload_accounts=True))
            for c in (self.account, self.campaign, self.project):
                c.currentIndexChanged.connect(lambda _i: self._filters_changed())
            self.b_export.clicked.connect(self.export_log)
        # ---- counters
        body = QHBoxLayout()
        body.setSpacing(24)
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        grid.addWidget(QLabel(""), 0, 0)
        self.cells: dict[tuple[str, str], QLabel] = {}
        for ci, (key, title, role) in enumerate(COLS, start=1):
            h = QLabel(title)
            h.setProperty("role", "small")
            h.setStyleSheet(f"color: {theme.hex_(theme.fg_role(role))}; font-weight: 600;")
            h.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(h, 0, ci)
        self._col_headers = [grid.itemAtPosition(0, i).widget() for i in range(1, len(COLS) + 1)]
        for ri, (pk, ptitle) in enumerate(ROWS, start=1):
            grid.addWidget(label(ptitle, "muted"), ri, 0)
            for ci, (key, _t, _r) in enumerate(COLS, start=1):
                v = QLabel("0")
                v.setFont(theme.tabular(theme.font("h2")))
                v.setAlignment(Qt.AlignmentFlag.AlignRight)
                self.cells[(pk, key)] = v
                grid.addWidget(v, ri, ci)
        grid.setColumnStretch(0, 1)
        body.addLayout(grid, 3)
        side = QVBoxLayout()
        side.setSpacing(6)
        rate_row = QHBoxLayout()
        rate_row.setSpacing(8)
        self.rate = QLabel("n/a")
        self.rate.setFont(theme.tabular(theme.font("display")))
        rate_row.addWidget(self.rate)
        rc = QVBoxLayout()
        rc.setSpacing(0)
        rc.addWidget(label("success rate", "small"))
        self.rate7 = label("", "small")
        rc.addWidget(self.rate7)
        rate_row.addLayout(rc)
        rate_row.addStretch(1)
        side.addLayout(rate_row)
        self.bars = MiniBars()
        side.addWidget(self.bars)
        side.addWidget(label("Sent per day, last 14 days", "small"))
        body.addLayout(side, 2)
        self.add(body)
        # ---- per-account cap usage
        self.usage_box = QVBoxLayout()
        self.usage_box.setSpacing(6)
        self.usage_title = label("Today against each account's daily limit", "small")
        self.add(divider())
        self.add(self.usage_title)
        self.add(self.usage_box)
        # ---- last failures
        self.fail_title = label("Last failures", "small")
        self.fail_box = QVBoxLayout()
        self.fail_box.setSpacing(0)
        self.fail_holder = QWidget()
        fl = QVBoxLayout(self.fail_holder)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(2)
        fl.addWidget(divider())
        fl.addWidget(self.fail_title)
        fl.addLayout(self.fail_box)
        self.add(self.fail_holder)
        self.no_fail = label("No failures. Everything that was sent went out cleanly.", "small")
        fl.addWidget(self.no_fail)

        self.timer = QTimer(self)
        self.timer.setInterval(2500)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        ctl = self.rt.controller
        ctl.queueChanged.connect(self._soon)
        ctl.statusChanged.connect(lambda _c: self._run_line())
        ctl.runFinished.connect(lambda *_a: self._soon())
        self.rt.accountsChanged.connect(lambda _c: self._reload_filter_lists())
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(300)
        self._debounce.timeout.connect(self.refresh_now)
        if not compact:
            self._reload_filter_lists()
        self.refresh_now()

    # ---- filters
    def _reload_filter_lists(self) -> None:
        if self.compact:
            return
        ch = self.channel.value()
        for combo, keep in ((self.account, self.account.currentData()), (self.campaign, self.campaign.currentData()),
                            (self.project, self.project.currentData())):
            combo.blockSignals(True)
            combo.clear()
        self.account.addItem("All accounts", None)
        for c in (["whatsapp", "email"] if ch in (None, "all") else [ch]):
            for a in self.rt.accounts(c):
                self.account.addItem(f"{a.label}" if ch not in (None, "all") else
                                     f"{a.label} ({CHANNEL_NAME[c]})", a.id)
        self.campaign.addItem("All campaigns", None)
        for c in self.ctx.repo.list_campaigns(None):
            if ch in (None, "all") or c["channel"] == ch:
                self.campaign.addItem(c["name"], c["id"])
        self.project.addItem("All projects", None)
        for p in self.ctx.repo.list_projects(True):
            self.project.addItem(p["name"], p["id"])
        for combo, want in ((self.account, self.filters.account_id), (self.campaign, self.filters.campaign_id),
                            (self.project, self.filters.project_id)):
            i = combo.findData(want)
            combo.setCurrentIndex(max(0, i))
            combo.blockSignals(False)

    def _filters_changed(self, reload_accounts: bool = False) -> None:
        if reload_accounts:
            self.filters.account_id = None
            self.filters.campaign_id = None
            self._reload_filter_lists()
        ch = self.channel.value()
        self.filters = msg_stats.Filters(None if ch in (None, "all") else ch, self.account.currentData(),
                                         self.campaign.currentData(), self.project.currentData())
        self.refresh_now()

    # ---- data
    def _soon(self) -> None:
        if not self._debounce.isActive():
            self._debounce.start()

    def _tick(self) -> None:
        if self.isVisible():
            self.refresh_now()

    def refresh_now(self) -> None:
        kw = self.rt.controller._time_kwargs()
        now = kw.get("clock", time.time)()
        self.stats = s = msg_stats.compute(self.ctx.repo, self.filters, now=now, tz=kw.get("tz"),
                                           failures=3 if self.compact else 10)
        for pk, _t in ROWS:
            for key, _title, role in COLS:
                n = s.periods[pk][key]
                lb = self.cells[(pk, key)]
                lb.setText(f"{n:,}")
                if n and key in ("sent", "failed", "needs_review"):
                    color = theme.hex_(theme.fg_role(role))
                else:
                    color = theme.hex_("text" if n else "text_faint")
                lb.setStyleSheet(f"color: {color};")
        self.rate.setText(msg_stats.rate_text(s.success_rate))
        self.rate7.setText(f"last 7 days: {msg_stats.rate_text(s.success_rate_7d)}")
        self.bars.set_data(s.per_day)
        self._usage()
        self._failures(s.failures)
        self._run_line()
        self.changed.emit()

    def _usage(self) -> None:
        while self.usage_box.count():
            it = self.usage_box.takeAt(0)
            if it.layout():
                while it.layout().count():
                    w = it.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()
            elif it.widget():
                it.widget().deleteLater()
        rows = []
        for ch in (["whatsapp", "email"] if not self.filters.channel else [self.filters.channel]):
            try:
                pool = self.rt.pool(ch, [a.id for a in self.rt.accounts(ch)] or None, False)
                if self.filters.account_id not in (None, ""):
                    pool.accounts = [a for a in pool.accounts if a.id == str(self.filters.account_id)]
                now = self.rt.controller._time_kwargs().get("clock", time.time)()
                for u in pool.usage(now):
                    rows.append((ch, u))
            except Exception:  # noqa: BLE001
                continue
        self.usage_title.setVisible(bool(rows))
        for ch, u in rows:
            r = QHBoxLayout()
            r.setSpacing(10)
            name = label(f"{u['label']}" + ("" if self.filters.channel else f"  ·  {CHANNEL_NAME[ch]}"), None)
            name.setMinimumWidth(180)
            name.setMaximumWidth(260)
            bar = CapBar()
            bar.set_value(u["sent_today"], u["cap"])
            txt = label(f"{u['sent_today']} / {u['cap']}", "small")
            txt.setMinimumWidth(56)
            st = Badge(u["status_text"], role="success" if u["usable"] and not u["capped"] else
                       "danger" if u["capped"] else "warning")
            r.addWidget(name)
            r.addWidget(bar, 1)
            r.addWidget(txt)
            r.addWidget(st)
            wrap = QWidget()
            wrap.setLayout(r)
            self.usage_box.addWidget(wrap)

    def _failures(self, items: list[msg_stats.Failure]) -> None:
        while self.fail_box.count():
            it = self.fail_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for f in items:
            row = FailureRow(f)
            row.retry.connect(self._retry)
            row.review.connect(self._review)
            self.fail_box.addWidget(row)
        self.no_fail.setVisible(not items)
        self.fail_title.setText(f"Last {len(items)} failure{'s' if len(items) != 1 else ''}"
                                if items else "Last failures")

    def _run_line(self) -> None:
        ctl = self.rt.controller
        bits = []
        for ch in ("whatsapp", "email"):
            st = ctl.states[ch]
            if st.state == "idle" and not ctl.fault(ch):
                continue
            bits.append(f"{CHANNEL_NAME[ch]}: {ctl.status_text(ch)}")
        self.run_line.setText("   ·   ".join(bits) if bits else "Runner idle")

    # ---- actions
    def _retry(self, queue_id: int) -> None:
        n = queue_view.retry_items(self.ctx.repo, [queue_id])
        self.ctx.toast("Message back in the queue" if n else "Nothing to retry", "success" if n else "info")
        self.ctx.leadsChanged.emit()
        self.rt.controller.queueChanged.emit()
        self.refresh_now()

    def _review(self, queue_id: int) -> None:
        from .banners import ReviewDialog
        dlg = ReviewDialog(self.ctx, None, [queue_id])
        dlg.resolved.connect(lambda _n: (self.refresh_now(), self.rt.controller.reviewChanged.emit(),
                                         self.rt.controller.queueChanged.emit()))
        dlg.exec()

    def export_log(self, path: str | None = None) -> int:
        """Send log as CSV (one row per attempted / decided message)."""
        if path is None:
            default = paths.exports_dir() / f"send-log-{datetime.now():%Y%m%d-%H%M}.csv"
            path, _ = QFileDialog.getSaveFileName(self, "Export send log", str(default), "CSV (*.csv)")
            if not path:
                return 0
        n = sendlog.export_send_log(self.ctx.repo, path, self.filters.channel)
        self.ctx.toast(f"Send log exported: {n:,} row{'s' if n != 1 else ''}", "success",
                       action=("Show file", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))))
        return n


class CompactStatus(MessagingStatusPanel):
    """Dashboard widget: the same numbers without filters; 'Open Outreach' in the header."""

    def __init__(self, ctx) -> None:
        super().__init__(ctx, compact=True)
        self.title_label.setText("Messaging")
        self.b_open = button("Open Outreach", "arrow-right", None, "sm")
        self.b_open.clicked.connect(lambda: ctx.navigate("outreach"))
        self.add_action(self.b_open)
