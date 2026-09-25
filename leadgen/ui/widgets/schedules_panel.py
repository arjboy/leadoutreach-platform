"""Schedules (Outreach > Schedules): cron-style "send X messages at HH:MM on these weekdays" jobs.

Friendly editor (time, weekday chips, one-off date, count, delay window, quiet hours) plus an advanced 5-field cron
field with validation and a 'next 5 runs' preview. Per schedule: enable toggle, run now, missed-run policy, history.
Honest limit shown in the UI: schedules only run while LeadOutreach is open (opt-in tray + start-with-Windows toggles).
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QHeaderView,
                               QLineEdit, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...services import accounts as acct_mod
from ...services import cron, lead_sources, scheduler
from ...services.scheduler import WEEKDAY_NAMES
from .. import fmt, runtime
from .badge import Badge
from .base import Card, FlowLayout, Segmented, button, divider, hbox, label, set_prop
from .dialogs import ConfirmDialog, StyledDialog
from .empty_state import EmptyState

CHANNEL_NAME = {"whatsapp": "WhatsApp", "email": "Email"}
SOURCE_LABELS = {"queue": "Send from the queue / campaign", "fresh": "Only fresh leads (never contacted)",
                 "random_fresh": "Random fresh leads"}
STATUS_ROLE = {"running": "info", "done": "success", "skipped": "neutral", "paused": "danger", "cancelled": "neutral",
               "failed": "danger"}
STATUS_TEXT = {"running": "Running", "done": "Done", "skipped": "Skipped", "paused": "Paused (problem)",
               "cancelled": "Cancelled", "failed": "Failed"}


class TwoDigit(QSpinBox):
    def textFromValue(self, v: int) -> str:  # noqa: N802
        return f"{v:02d}"


def _local_text(ts: float | None, with_day: bool = True) -> str:
    if ts is None:
        return "-"
    d = datetime.fromtimestamp(ts)
    today = datetime.now().date()
    if d.date() == today:
        return f"Today {d:%H:%M}"
    if (d.date() - today).days == 1:
        return f"Tomorrow {d:%H:%M}"
    return d.strftime("%a %d %b %H:%M") if with_day else d.strftime("%H:%M")


# ---------------------------------------------------------------------------
# editor
# ---------------------------------------------------------------------------
class ScheduleEditor(StyledDialog):
    """Create / edit one schedule. ``row`` = existing schedules row (dict) or None."""

    def __init__(self, ctx, channel: str, row: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent or getattr(ctx, "window", None), "Edit schedule" if row else "New schedule",
                         "LeadOutreach sends the messages by itself at the chosen time, with the same safety checks as a "
                         "manual run. It only runs while LeadOutreach is open.", "calendar", width=720)
        self.ctx = ctx
        self.rt = runtime.of(ctx)
        self.row = dict(row) if row is not None else None
        self.saved_id: int | None = None
        d = self.row or dict(scheduler._DEFAULTS, channel=channel, name="", accounts="[]")
        self._d = d

        self.name = QLineEdit(d.get("name") if self.row else "")
        self.name.setPlaceholderText("e.g. Morning push, weekdays")
        self.content.addWidget(label("Name", "section"))
        self.content.addWidget(self.name)
        self.channel_seg = Segmented([("whatsapp", "WhatsApp"), ("email", "Email")], d["channel"])
        self.channel_seg.changed.connect(self._channel_changed)
        self.content.addWidget(self.channel_seg)

        # ---- when
        self.content.addWidget(label("When", "section"))
        self.kind = Segmented([("weekly", "Weekly"), ("once", "One-off"), ("cron", "Advanced (cron)")],
                              d["kind"] if d["kind"] in ("weekly", "once", "cron") else "weekly")
        self.kind.changed.connect(lambda _k: self._kind_changed())
        self.content.addWidget(self.kind)
        h, m = scheduler.parse_hhmm(d["time_hhmm"]) if d.get("time_hhmm") else (10, 0)
        self.hour, self.minute = TwoDigit(), TwoDigit()
        self.hour.setRange(0, 23)
        self.minute.setRange(0, 59)
        self.hour.setValue(h)
        self.minute.setValue(m)
        self.time_row = QWidget()
        tr = hbox(label("At", "muted"), self.hour, label(":", "h3"), self.minute, "stretch", spacing=8)
        self.time_row.setLayout(tr)
        self.content.addWidget(self.time_row)
        self.days_box = QWidget()
        holder = FlowLayout(self.days_box, 6)
        self.day_btns: list[QPushButton] = []
        on_days = set(scheduler.parse_weekdays(d.get("weekdays") or "0,1,2,3,4"))
        for i, nm in enumerate(WEEKDAY_NAMES):
            b = QPushButton(nm)
            b.setCheckable(True)
            b.setChecked(i in on_days)
            b.setProperty("pill", True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.toggled.connect(lambda _c: self._refresh_preview())
            holder.addWidget(b)
            self.day_btns.append(b)
        self.content.addWidget(self.days_box)
        self.once_date = QLineEdit(((d.get("run_at") or "")[:10]) if self.row and d["kind"] == "once" else
                                   datetime.now().strftime("%Y-%m-%d"))
        self.once_date.setPlaceholderText("YYYY-MM-DD")
        self.once_date.setMaximumWidth(150)
        self.once_row = QWidget()
        self.once_row.setLayout(hbox(label("On", "muted"), self.once_date, label("(the time above)", "small"),
                                     "stretch", spacing=8))
        self.content.addWidget(self.once_row)
        self.cron_edit = QLineEdit(d.get("cron_expr") or "")
        self.cron_edit.setPlaceholderText("minute hour day-of-month month day-of-week, e.g. 0 10 * * 1-5")
        self.cron_row = QWidget()
        cl = QVBoxLayout(self.cron_row)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(4)
        cl.addWidget(self.cron_edit)
        self.cron_hint = label("", "small", wrap=True)
        cl.addWidget(self.cron_hint)
        self.cron_row.setMinimumHeight(72)
        self.content.addWidget(self.cron_row)
        self.preview = label("", "small", wrap=True)
        self.content.addWidget(self.preview)
        for w in (self.hour, self.minute):
            w.valueChanged.connect(lambda _v: self._refresh_preview())
        self.cron_edit.textChanged.connect(lambda _t: self._refresh_preview())
        self.once_date.textChanged.connect(lambda _t: self._refresh_preview())

        # ---- what
        self.content.addWidget(divider())
        self.content.addWidget(label("What to send", "section"))
        self.count = QSpinBox()
        self.count.setRange(1, 100000)
        self.count.setValue(int(d.get("count") or 10))
        self.max_run = QSpinBox()
        self.max_run.setRange(0, 100000)
        self.max_run.setSpecialValueText("no extra limit")
        self.max_run.setValue(int(d.get("max_per_run") or 0))
        self.content.addLayout(hbox(label("Send", "muted"), self.count, label("messages per run", "muted"),
                                    label("· never more than", "muted"), self.max_run, "stretch", spacing=8))
        self.source = QComboBox()
        for k, t in SOURCE_LABELS.items():
            self.source.addItem(t, k)
        self.source.setCurrentIndex(max(0, self.source.findData(d.get("source_mode") or "queue")))
        self.project = QComboBox()
        self.campaign = QComboBox()
        self.template = QComboBox()
        self.score = QComboBox()
        for txt, val in (("Any score", ""), ("High only", "High"), ("Medium only", "Medium"), ("Low only", "Low")):
            self.score.addItem(txt, val)
        self.city = QLineEdit()
        self.city.setPlaceholderText("City (optional)")
        self.content.addWidget(self.source)
        self.lead_row = QWidget()
        lr = hbox(self.project, self.score, self.city, spacing=8)
        self.lead_row.setLayout(lr)
        self.content.addWidget(self.lead_row)
        self.content.addLayout(hbox(label("Campaign", "muted"), self.campaign, label("Template", "muted"),
                                    self.template, spacing=8))
        self.source.currentIndexChanged.connect(lambda _i: self._source_changed())
        self._fill_lists()

        # ---- accounts
        self.content.addWidget(label("Accounts", "section"))
        self.acct_holder = QWidget()
        self.acct_flow = FlowLayout(self.acct_holder, 8)
        self.acct_checks: dict[str, QCheckBox] = {}
        self.content.addWidget(self.acct_holder)
        self.acct_note = label("", "small", wrap=True)
        self.content.addWidget(self.acct_note)
        self._fill_accounts()

        # ---- timing
        self.content.addWidget(divider())
        self.content.addWidget(label("Pace", "section"))
        self.dmin, self.dmax = QSpinBox(), QSpinBox()
        for s in (self.dmin, self.dmax):
            s.setRange(0, 3600)
            s.setSuffix(" s")
        self.dmin.setValue(int(d.get("delay_min") or 45))
        self.dmax.setValue(int(d.get("delay_max") or 120))
        self.content.addLayout(hbox(label("Wait between messages", "muted"), self.dmin, label("to", "muted"),
                                    self.dmax, "stretch", spacing=8))
        self.respect = QCheckBox("Respect quiet hours")
        self.respect.setChecked(bool(d.get("respect_quiet", 1)))
        self.qs, self.qe = TwoDigit(), TwoDigit()
        for s in (self.qs, self.qe):
            s.setRange(0, 23)
            s.setSuffix(":00")
        self.qs.setValue(int(d.get("quiet_start", 21)))
        self.qe.setValue(int(d.get("quiet_end", 9)))
        self.content.addLayout(hbox(self.respect, label("no sending from", "muted"), self.qs, label("until", "muted"),
                                    self.qe, "stretch", spacing=8))
        self.respect.toggled.connect(lambda on: (self.qs.setEnabled(on), self.qe.setEnabled(on)))
        self.qs.setEnabled(self.respect.isChecked())
        self.qe.setEnabled(self.respect.isChecked())

        # ---- missed runs
        self.content.addWidget(label("If LeadOutreach was closed at the planned time", "section"))
        self.missed = Segmented([("run_late", "Run late, within"), ("skip", "Skip that run")],
                                d.get("missed_policy") or "run_late")
        self.grace = QSpinBox()
        self.grace.setRange(1, 1440)
        self.grace.setSuffix(" min")
        self.grace.setValue(int(d.get("grace_minutes") or 60))
        self.missed.changed.connect(lambda k: self.grace.setEnabled(k == "run_late"))
        self.grace.setEnabled(self.missed.value() == "run_late")
        self.content.addLayout(hbox(self.missed, self.grace, "stretch", spacing=8))

        self.error = label("", "small")
        self.error.setStyleSheet("color: #D63D4B;")
        self.error.setWordWrap(True)
        self.content.addWidget(self.error)

        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = button("Save schedule", "check", "primary")
        self.ok_btn.clicked.connect(self._save)
        self.buttons.addWidget(cancel)
        self.buttons.addWidget(self.ok_btn)
        self._apply_source_filters(d)
        self._kind_changed()
        self._source_changed()

    # ---- lists
    def channel(self) -> str:
        return self.channel_seg.value() or "whatsapp"

    def _fill_lists(self) -> None:
        repo, ch = self.ctx.repo, self.channel()
        d = self._d
        self.project.blockSignals(True)
        self.project.clear()
        self.project.addItem("All projects", None)
        for p in repo.list_projects():
            self.project.addItem(p["name"], p["id"])
        self.project.setCurrentIndex(max(0, self.project.findData(d.get("project_id"))))
        self.project.blockSignals(False)
        self.campaign.clear()
        self.campaign.addItem("Any campaign / whole queue", None)
        for c in repo.list_campaigns(None):
            if c["channel"] == ch:
                self.campaign.addItem(c["name"], c["id"])
        self.campaign.setCurrentIndex(max(0, self.campaign.findData(d.get("campaign_id"))))
        self.template.clear()
        self.template.addItem("Choose a template" if False else "No template (queue mode)", None)
        for t in repo.list_templates(ch):
            self.template.addItem(t["name"], t["id"])
        self.template.setCurrentIndex(max(0, self.template.findData(d.get("template_id"))))

    def _apply_source_filters(self, d: dict) -> None:
        try:
            f = json.loads(d.get("source_filters") or "{}")
        except ValueError:
            f = {}
        self.score.setCurrentIndex(max(0, self.score.findData(f.get("score", ""))))
        self.city.setText(f.get("city", "") or "")

    def _fill_accounts(self) -> None:
        while self.acct_flow.count():
            it = self.acct_flow.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.acct_checks = {}
        sel = set(acct_mod.from_json_ids(self._d.get("accounts")))
        accs = self.rt.accounts(self.channel())
        for a in accs:
            cb = QCheckBox(f"{a.label}")
            cb.setChecked(a.id in sel)
            cb.toggled.connect(lambda _c: self._acct_note())
            self.acct_flow.addWidget(cb)
            self.acct_checks[a.id] = cb
        if not accs:
            self.acct_note.setText(f"No {CHANNEL_NAME[self.channel()]} account is set up yet. Add one in Settings, "
                                   "then choose it here.")
        else:
            self._acct_note()

    def _acct_note(self) -> None:
        n = sum(1 for c in self.acct_checks.values() if c.isChecked())
        self.acct_note.setText("None ticked: uses the active / default account." if n == 0 else
                               "One account." if n == 1 else
                               f"{n} accounts: messages rotate round-robin; each keeps its own daily limit.")

    def _channel_changed(self, _c: str) -> None:
        self._d = {**self._d, "accounts": "[]", "campaign_id": None, "template_id": None}
        self._fill_lists()
        self._fill_accounts()

    # ---- visibility + preview
    def _kind_changed(self) -> None:
        k = self.kind.value()
        self.days_box.setVisible(k == "weekly")
        self.once_row.setVisible(k == "once")
        self.cron_row.setVisible(k == "cron")
        self.time_row.setVisible(k != "cron")
        self._refresh_preview()
        self.adjustSize()

    def _source_changed(self) -> None:
        fresh = self.source.currentData() in ("fresh", "random_fresh")
        self.lead_row.setVisible(fresh)
        self.template.setEnabled(fresh)
        self.campaign.setEnabled(True)
        self.adjustSize()

    def draft_row(self) -> dict[str, Any]:
        """The schedule as currently entered (a plain dict shaped like a schedules row)."""
        days = ",".join(str(i) for i, b in enumerate(self.day_btns) if b.isChecked())
        filters = {}
        if self.score.currentData():
            filters["score"] = self.score.currentData()
        if self.city.text().strip():
            filters["city"] = self.city.text().strip()
        return {
            "name": self.name.text().strip() or "Schedule", "enabled": int(self.row["enabled"]) if self.row else 1,
            "kind": self.kind.value(), "time_hhmm": f"{self.hour.value():02d}:{self.minute.value():02d}",
            "weekdays": days, "run_at": f"{self.once_date.text().strip()} {self.hour.value():02d}:"
                                        f"{self.minute.value():02d}",
            "cron_expr": self.cron_edit.text().strip(), "channel": self.channel(),
            "accounts": acct_mod.to_json_ids([i for i, c in self.acct_checks.items() if c.isChecked()]),
            "rotate": 1 if sum(1 for c in self.acct_checks.values() if c.isChecked()) > 1 else 0,
            "project_id": self.project.currentData(), "campaign_id": self.campaign.currentData(),
            "template_id": self.template.currentData(), "source_mode": self.source.currentData(),
            "source_filters": json.dumps(filters), "count": self.count.value(), "max_per_run": self.max_run.value(),
            "delay_min": self.dmin.value(), "delay_max": self.dmax.value(), "quiet_start": self.qs.value(),
            "quiet_end": self.qe.value(), "respect_quiet": 1 if self.respect.isChecked() else 0,
            "missed_policy": self.missed.value() or "run_late", "grace_minutes": self.grace.value(),
        }

    def _refresh_preview(self) -> None:
        row = scheduler._Row(self.draft_row())
        if self.kind.value() == "cron":
            err = cron.validate(row["cron_expr"])
            self.cron_hint.setText(err or "Valid. " + (cron.describe(row["cron_expr"])
                                                        if cron.describe(row["cron_expr"]) != row["cron_expr"] else ""))
            self.cron_hint.setStyleSheet("color: #D63D4B;" if err else "")
        err = scheduler.validate_schedule(scheduler._Row({**row, "source_mode": "queue"}))
        if err:
            self.preview.setText("Next runs: " + err)
            return
        runs = scheduler.occurrences(row, self.rt.scheduler.clock(), 5, self.rt.scheduler.tz)
        self.preview.setText("Next 5 runs: " + ("  ·  ".join(_local_text(t) for t in runs) if runs else
                                                 "none (that time has passed)"))

    def next_runs(self) -> list[float]:
        row = scheduler._Row(self.draft_row())
        return scheduler.occurrences(row, self.rt.scheduler.clock(), 5, self.rt.scheduler.tz)

    # ---- save
    def _save(self) -> None:
        row = self.draft_row()
        if not row["name"] or row["name"] == "Schedule" and not self.name.text().strip():
            row["name"] = f"{CHANNEL_NAME[row['channel']]} {row['time_hhmm']}"
        if row["source_mode"] == "queue":
            row["template_id"] = row["template_id"] or None
        try:
            if self.row:
                self.rt.scheduler.update_schedule(int(self.row["id"]), **row)
                self.saved_id = int(self.row["id"])
            else:
                self.saved_id = self.rt.scheduler.add_schedule(**row)
        except ValueError as e:
            self.error.setText(str(e))
            self.adjustSize()
            return
        self.rt.schedulesChanged.emit()
        self.accept()


# ---------------------------------------------------------------------------
# list + history
# ---------------------------------------------------------------------------
class ScheduleRow(QFrame):
    edit = Signal(int)
    delete = Signal(int)
    runNow = Signal(int)
    toggled = Signal(int, bool)

    def __init__(self, row: Any, next_ts: float | None, last: Any) -> None:
        super().__init__()
        self.sid = int(row["id"])
        set_prop(self, "card", "flat")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(12)
        self.enabled = QCheckBox()
        self.enabled.setChecked(bool(row["enabled"]))
        self.enabled.setToolTip("Enabled")
        self.enabled.toggled.connect(lambda on: self.toggled.emit(self.sid, on))
        lay.addWidget(self.enabled, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(row["name"], "h3"))
        self.badge = Badge("On" if row["enabled"] else "Off", role="success" if row["enabled"] else "neutral")
        top.addWidget(self.badge)
        top.addStretch(1)
        col.addLayout(top)
        src = SOURCE_LABELS.get(row["source_mode"], row["source_mode"]).split(" (")[0]
        col.addWidget(label(f"{scheduler.describe_schedule(row)}  ·  up to {row['count']} messages  ·  {src}", "muted"))
        nxt = f"Next run: {_local_text(next_ts)}" if row["enabled"] and next_ts else (
            "Disabled" if not row["enabled"] else "No upcoming run")
        lastt = ""
        if last is not None:
            lastt = (f"  ·  Last: {STATUS_TEXT.get(last['status'], last['status'])}"
                     + (f" ({last['sent']} sent, {last['failed']} failed)" if last["status"] in ("done", "paused")
                        else ""))
        col.addWidget(label(nxt + lastt, "small"))
        lay.addLayout(col, 1)
        for text, icon, sig in (("Run now", "play", self.runNow), ("Edit", "edit", self.edit),
                                ("Delete", "trash", self.delete)):
            b = button(text, icon, None, "sm")
            b.clicked.connect(lambda _=False, s=sig: s.emit(self.sid))
            lay.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
            setattr(self, "b_" + text.split()[0].lower(), b)


class SchedulesPanel(QWidget):
    """The Schedules section for one channel."""
    changed = Signal()

    def __init__(self, ctx, channel: str) -> None:
        super().__init__()
        self.ctx, self.channel = ctx, channel
        self.rt = runtime.of(ctx)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(label("Scheduled sending", "h3"))
        head.addStretch(1)
        self.b_new = button("New schedule", "plus", "primary", "sm")
        self.b_new.clicked.connect(lambda: self.open_editor())
        head.addWidget(self.b_new)
        lay.addLayout(head)
        note = QFrame()
        set_prop(note, "notice", "info")
        nl = QVBoxLayout(note)
        nl.setContentsMargins(14, 10, 14, 10)
        nl.setSpacing(6)
        nl.addWidget(label("Schedules only run while LeadOutreach is open. To keep them running, leave LeadOutreach open, "
                           "or turn on the options below (both are off until you choose them).", None, wrap=True))
        from .background_toggles import BackgroundToggles
        self.bg = BackgroundToggles(ctx)
        nl.addWidget(self.bg)
        lay.addWidget(note)
        self.list_box = QVBoxLayout()
        self.list_box.setSpacing(8)
        lay.addLayout(self.list_box)
        self.empty = EmptyState("No schedules yet", "Create one to send a set number of messages at a fixed time, "
                                "for example 20 WhatsApp messages at 10:00 on weekdays.", kind="history", compact=True)
        lay.addWidget(self.empty)
        lay.addWidget(label("Run history", "h3"))
        self.history = QTableWidget(0, 8)
        self.history.setHorizontalHeaderLabels(["Started", "Schedule", "Trigger", "Sent", "Failed", "Skipped",
                                                "Status", "Reason"])
        self.history.verticalHeader().hide()
        self.history.setShowGrid(False)
        self.history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.history.verticalHeader().setDefaultSectionSize(38)
        hh = self.history.horizontalHeader()
        for i in range(7):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.history.setMinimumHeight(190)
        lay.addWidget(self.history)
        self.no_history = label("Nothing has run yet.", "small")
        lay.addWidget(self.no_history)
        lay.addStretch(1)
        self.rt.schedulesChanged.connect(self.refresh)
        self.refresh()

    # ---- data
    def refresh(self) -> None:
        while self.list_box.count():
            it = self.list_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        repo = self.ctx.repo
        rows = repo.list_schedules(self.channel)
        for r in rows:
            runs = repo.list_schedule_runs(int(r["id"]), 1)
            w = ScheduleRow(r, self.rt.scheduler.next_run(r), runs[0] if runs else None)
            w.edit.connect(self.open_editor)
            w.delete.connect(self.delete)
            w.runNow.connect(self.run_now)
            w.toggled.connect(self._toggle)
            self.list_box.addWidget(w)
        self.empty.setVisible(not rows)
        hist = [h for h in repo.list_schedule_runs(None, 60)
                if (repo.get_schedule(h["schedule_id"]) or {"channel": ""})["channel"] == self.channel][:25]
        self.history.setRowCount(len(hist))
        for i, h in enumerate(hist):
            vals = (fmt.ago(h["started_at"]) if h["started_at"] else "-", h["schedule_name"] or "(deleted)",
                    "Manual" if h["trigger"] == "manual" else "Schedule", str(h["sent"]), str(h["failed"]),
                    str(h["skipped"]), STATUS_TEXT.get(h["status"], h["status"]), h["reason"] or "")
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setToolTip(v if c == 7 else "")
                self.history.setItem(i, c, it)
        self.history.setVisible(bool(hist))
        self.no_history.setVisible(not hist)
        self.changed.emit()

    # ---- actions
    def open_editor(self, schedule_id: int | None = None, run: bool = True) -> ScheduleEditor:
        row = self.ctx.repo.get_schedule(schedule_id) if schedule_id else None
        dlg = ScheduleEditor(self.ctx, self.channel, row)
        if run:
            dlg.exec()
            self.refresh()
        return dlg

    def _toggle(self, sid: int, on: bool) -> None:
        self.rt.scheduler.set_enabled(sid, on)
        self.refresh()

    def delete(self, sid: int, confirm: bool = True) -> None:
        row = self.ctx.repo.get_schedule(sid)
        if row is None:
            return
        if confirm and not ConfirmDialog.ask(self, f"Delete '{row['name']}'?",
                                             "The schedule and its run history are removed. Messages already sent "
                                             "stay in the queue history.", "Delete", danger=True):
            return
        self.ctx.repo.delete_schedule(sid)
        self.rt.schedulesChanged.emit()

    def run_now(self, sid: int) -> None:
        """Manual 'Run now': same guarded path as a scheduled run (pre-flight checks, contact history, caps)."""
        ok, reason = self.rt.run_schedule_now(sid)
        if not ok:
            self.ctx.toast(f"Not started: {reason}", "warning", timeout=7000)
        self.refresh()
