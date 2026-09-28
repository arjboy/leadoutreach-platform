"""Lead detail panel shown in the right-side drawer."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea, QVBoxLayout, QWidget,
)

from ... import entitlements as ents
from ...ai_keystore import AIKeystore
from ...db.repo import PIPELINES, STATUSES
from ...services import ai_routing, lead_insight, usage_meter
from ...services.phone import display_phone, wa_link
from .. import fmt, icons, theme
from ..widgets import Badge, TagInput, button, divider, label
from ..widgets.base import LayoutButton, plain_tip
from ..widgets.project import ProjectChip


class _ContactRow(LayoutButton):
    """Click anywhere on the row to copy the value."""
    copied = Signal(str, str)

    def __init__(self, icon: str, title: str, value: str, copy_value: str | None = None,
                 link: str | None = None) -> None:
        super().__init__(50)
        self.setProperty("variant", "ghost")
        self.setCursor(Qt.CursorShape.PointingHandCursor if value else Qt.CursorShape.ArrowCursor)
        self.setToolTip("Click to copy" if value else "")
        self._value = copy_value or value
        self._title = title
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 6, 4)
        lay.setSpacing(12)
        ic = QLabel()
        ic.setFixedSize(16, 16)
        ic.setPixmap(icons.pixmap(icon, "text_faint", 16))
        theme.on_change(lambda *_: ic.setPixmap(icons.pixmap(icon, "text_faint", 16)), ic)
        lay.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label(title, "caption"))
        v = label(value or "Not available", None if value else "faint")
        v.setStyleSheet("font-size: 13px;" if value else "")
        col.addWidget(v)
        lay.addLayout(col, 1)
        if value:
            cp = QLabel()
            cp.setPixmap(icons.pixmap("copy", "text_faint", 14))
            theme.on_change(lambda *_: cp.setPixmap(icons.pixmap("copy", "text_faint", 14)), cp)
            lay.addWidget(cp)
        if link:
            ob = button("", "external", "ghost", "sm", tooltip="Open")
            ob.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(link)))
            lay.addWidget(ob)
        self.clicked.connect(self._copy)

    def _copy(self) -> None:
        if self._value:
            QGuiApplication.clipboard().setText(self._value)
            self.copied.emit(self._title, self._value)


class LeadDetail(QWidget):
    changed = Signal(int, dict)      # lead id, fields written
    deleteRequested = Signal(int)
    suppressRequested = Signal(int)
    exportRequested = Signal(int)

    def __init__(self, ctx, lead: dict[str, Any]) -> None:
        super().__init__()
        self.ctx = ctx
        self.lead = dict(lead)
        self.lead_id = int(lead["id"])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        sa.setWidget(inner)
        outer.addWidget(sa, 1)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(24, 4, 24, 24)
        lay.setSpacing(16)

        # header
        name = label(lead.get("name") or "Unnamed business", "h1", wrap=True)
        lay.addWidget(name)
        meta = QHBoxLayout()
        meta.setSpacing(8)
        where = ", ".join(x for x in (lead.get("niche"), lead.get("city")) if x)
        if where:
            meta.addWidget(label(where, "muted"))
        meta.addStretch(1)
        pr = ctx.repo.get_project(lead["project_id"]) if lead.get("project_id") else None
        self.project_chip = None
        if pr is not None:
            self.project_chip = ProjectChip(pr["name"], pr["color"], max_width=220)
            self.project_chip.setToolTip(plain_tip(f"Project: {pr['name']}"))
            meta.addWidget(self.project_chip)
        lay.addLayout(meta)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.score_badge = Badge(lead.get("score") or "Medium", "score")
        chips.addWidget(self.score_badge)
        if lead.get("rating") is not None:
            chips.addWidget(Badge(f"★ {lead['rating']:.1f}" + (f"  {lead['reviews']:,} reviews"
                                                                      if lead.get("reviews") else ""),
                                  role="neutral", dot=False))
        if not (lead.get("website") or "").strip():
            chips.addWidget(Badge("No website", role="warning", dot=False))
        chips.addStretch(1)
        lay.addLayout(chips)

        # AI insight: read-only, BYOK-gated, never auto-triggered (no network call just from opening a lead) and
        # never touches outreach_queue / contact_history / any send path.
        self._ai_box = QVBoxLayout()
        self._ai_box.setSpacing(6)
        lay.addLayout(self._ai_box)
        if ents.current().allows("ai_byok"):
            self._render_ai_idle()

        # pipeline + status
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.addWidget(label("Pipeline", "caption"), 0, 0)
        grid.addWidget(label("Status", "caption"), 0, 1)
        self.pipeline = QComboBox()
        self.pipeline.addItems(list(PIPELINES))
        self.pipeline.setCurrentText(lead.get("pipeline") or "New")
        self.pipeline.currentTextChanged.connect(lambda v: self._save({"pipeline": v}, f"Pipeline set to {v}"))
        self.status = QComboBox()
        for s in STATUSES:
            self.status.addItem(s.capitalize(), s)
        self.status.setCurrentIndex(max(0, list(STATUSES).index(lead.get("status") or "new")))
        self.status.currentIndexChanged.connect(
            lambda _i: self._save({"status": self.status.currentData()}, f"Status set to {self.status.currentText()}"))
        grid.addWidget(self.pipeline, 1, 0)
        grid.addWidget(self.status, 1, 1)
        lay.addLayout(grid)

        lay.addWidget(divider())
        lay.addWidget(label("Contact", "section"))
        cc = ctx.country_code
        phone_disp = display_phone(lead.get("phone_norm") or "", cc) or (lead.get("phone") or "")
        specs = [
            ("phone", "Phone", phone_disp, "+" + lead["phone_norm"] if lead.get("phone_norm") else None,
             wa_link(lead.get("phone_norm") or "") or None),
            ("mail", "Email", lead.get("email") or "", None,
             fmt.safe_mailto(lead.get("email"))),
            ("globe", "Website", fmt.domain(lead.get("website")), lead.get("website") or None,
             self._http(lead.get("website"))),
            ("instagram", "Instagram", lead.get("instagram") or "", None, None),
            ("map-pin", "Address", lead.get("address") or "", None, fmt.safe_web_url(lead.get("place_url"))),
        ]
        box = QVBoxLayout()
        box.setSpacing(0)
        missing = []
        for ic, title, value, copy_value, link in specs:
            if not value:
                missing.append(title if title == "Instagram" else title.lower())
                continue
            r = _ContactRow(ic, title, value, copy_value, link)
            r.copied.connect(lambda t, v: self.ctx.toast(f"{t} copied to clipboard", "success", timeout=1800))
            box.addWidget(r)
        if lead.get("place_url") and not lead.get("address"):
            r = _ContactRow("map-pin", "Google Maps", "Open listing", lead["place_url"],
                            fmt.safe_web_url(lead["place_url"]))
            box.addWidget(r)
        lay.addLayout(box)
        if missing:
            miss = ", ".join(missing[:-1]) + (" or " if len(missing) > 1 else "") + missing[-1]
            lay.addWidget(label(f"No {miss} on file.", "faint", wrap=True))

        lay.addWidget(divider())
        lay.addWidget(label("Tags", "section"))
        self.tags = TagInput("Add a tag")
        try:
            existing = self._all_tags()
            self.tags.set_suggestions(existing)
        except Exception:
            pass
        self.tags.set_tags([t for t in (lead.get("tags") or "").split(",") if t.strip()])
        self.tags.changed.connect(lambda tags: self._save({"tags": ",".join(tags)}))
        lay.addWidget(self.tags)

        notes_head = QHBoxLayout()
        notes_head.addWidget(label("Notes", "section"))
        notes_head.addStretch(1)
        self.notes_state = label("", "faint")
        notes_head.addWidget(self.notes_state)
        lay.addLayout(notes_head)
        self.notes = QPlainTextEdit(lead.get("notes") or "")
        self.notes.setPlaceholderText("Anything worth remembering: who picked up, what they need, when to call back.")
        self.notes.setFixedHeight(110)
        self._notes_timer = QTimer(self)
        self._notes_timer.setSingleShot(True)
        self._notes_timer.setInterval(600)
        self._notes_timer.timeout.connect(self._save_notes)
        self.notes.textChanged.connect(lambda: (self.notes_state.setText("Editing…"), self._notes_timer.start()))
        lay.addWidget(self.notes)

        lay.addWidget(divider())
        lay.addWidget(label("Activity", "section"))
        self.activity_box = QVBoxLayout()
        self.activity_box.setSpacing(10)
        lay.addLayout(self.activity_box)
        self._load_activity()

        lay.addWidget(divider())
        lay.addWidget(label("Privacy", "section"))
        lay.addWidget(label("Export everything stored about this business, or remove it for good.", "small", wrap=True))
        priv = QHBoxLayout()
        priv.setSpacing(8)
        ex = button("Export data", "download", size="sm")
        ex.clicked.connect(lambda: self.exportRequested.emit(self.lead_id))
        dnc = button("Do not contact", "ban", size="sm")
        dnc.clicked.connect(lambda: self.suppressRequested.emit(self.lead_id))
        dl = button("Delete lead", "trash", "ghost", size="sm", icon_role="danger")
        dl.setStyleSheet(f"color: {theme.hex_('danger')};")
        dl.clicked.connect(lambda: self.deleteRequested.emit(self.lead_id))
        priv.addWidget(ex)
        priv.addWidget(dnc)
        priv.addStretch(1)
        priv.addWidget(dl)
        lay.addLayout(priv)
        lay.addStretch(1)

    @staticmethod
    def _http(url: str | None) -> str | None:
        return fmt.safe_web_url(url)          # http(s) only: scraped/imported websites are untrusted

    def _all_tags(self) -> list[str]:
        rows = self.ctx.repo.db.conn().execute(
            "SELECT DISTINCT tags FROM leads WHERE tags != '' LIMIT 500").fetchall()
        out: set[str] = set()
        for r in rows:
            out.update(t.strip() for t in r[0].split(",") if t.strip())
        return sorted(out)

    def _load_activity(self) -> None:
        items = [dict(a) for a in self.ctx.repo.get_activity(self.lead_id)][:20]
        items.append({"ts": self.lead.get("created_at"), "kind": "created",
                      "detail": "Added from " + {"maps": "Google Maps", "csv": "a CSV import", "xlsx": "an Excel import"}.get(
                          self.lead.get("source") or "", self.lead.get("source") or "manual entry")})
        for a in items:
            row = QHBoxLayout()
            row.setSpacing(10)
            dot = QLabel()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(f"background: {theme.hex_('accent' if a['kind'] != 'created' else 'border_strong')};"
                              f"border-radius: 4px;")
            row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(label(a.get("detail") or a.get("kind", "").capitalize(), None, wrap=True))
            col.addWidget(label(fmt.ago(a.get("ts")), "faint"))
            row.addLayout(col, 1)
            self.activity_box.addLayout(row)

    def _save(self, fields: dict[str, Any], log: str | None = None) -> None:
        try:
            self.ctx.repo.update_lead(self.lead_id, fields)
            if log:
                self.ctx.repo.log_activity(self.lead_id, "update", log)
        except ValueError as exc:
            self.ctx.toast(str(exc), "danger")
            return
        self.lead.update(fields)
        self.changed.emit(self.lead_id, fields)

    def _save_notes(self) -> None:
        self._save({"notes": self.notes.toPlainText()})
        self.notes_state.setText("Saved")

    # ---- AI insight (read-only; see services/lead_insight.py) ----
    def _clear_ai_box(self) -> None:
        while self._ai_box.count():
            it = self._ai_box.takeAt(0)
            if it.widget():
                it.widget().hide()          # takeAt() alone leaves it painted until deleteLater() actually fires
                it.widget().deleteLater()

    def _ai_provider_ready(self) -> bool:
        """True when a provider is routed for 'lead_insight' AND still exists in the keystore. Local only --
        no network call."""
        provider_id = ai_routing.provider_id_for_task(self.ctx.repo, lead_insight.TASK_KEY)
        if not provider_id:
            return False
        try:
            return AIKeystore().get(provider_id) is not None
        except Exception:  # noqa: BLE001 - a keystore hiccup must not break the lead detail panel
            return False

    def _render_ai_idle(self) -> None:
        self._clear_ai_box()
        if not self._ai_provider_ready():
            self._ai_box.addWidget(label("Set up an AI provider in Settings to see insights here.", "faint",
                                         wrap=True))
            return
        btn = button("Get AI insight", "sparkles", size="sm")
        btn.clicked.connect(self._request_ai_insight)
        self._ai_box.addWidget(btn, 0, Qt.AlignmentFlag.AlignLeft)

    def _request_ai_insight(self) -> None:
        self._clear_ai_box()
        self._ai_box.addWidget(label("Getting AI insight…", "faint"))
        self.ctx.run(lead_insight.generate_insight, self.ctx.repo, self.lead, on_result=self._ai_insight_done)

    def _ai_insight_done(self, result: "lead_insight.InsightResult") -> None:
        self._clear_ai_box()
        if result.ok:
            self._ai_box.addWidget(label(result.text, "small", wrap=True))
            regen = button("Regenerate", "sparkles", "ghost", size="sm")
            regen.clicked.connect(self._request_ai_insight)
            self._ai_box.addWidget(regen, 0, Qt.AlignmentFlag.AlignLeft)
            return
        if result.blocked_reason == "limit_reached":
            meter = usage_meter.meter_for(self.ctx.repo)
            name = meter.reached("ai_generations") or "ai_generations_per_day"
            msg = usage_meter.limit_message(name, ents.current().limit(name) or 0)
        elif result.blocked_reason == "not_entitled":
            msg = ents.not_included_message("ai_byok")
        elif result.blocked_reason == "no_provider":
            msg = "No AI provider is set up for this. Add one in Settings."
        else:
            msg = result.error or "Could not get an AI insight."
        self._ai_box.addWidget(label(msg, "faint", wrap=True))
        retry = button("Try again", "sparkles", "ghost", size="sm")
        retry.clicked.connect(self._request_ai_insight)
        self._ai_box.addWidget(retry, 0, Qt.AlignmentFlag.AlignLeft)
