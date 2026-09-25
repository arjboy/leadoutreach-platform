"""'Add to outreach queue' dialog: channel, template or custom text, merged preview, skip reasons, campaign."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from ...services import outreach, queue_view
from .base import Segmented, button, hbox, label, set_prop
from .dialogs import StyledDialog

CUSTOM = "custom"


class _PreviewCard(QFrame):
    def __init__(self, item: dict[str, Any], channel: str) -> None:
        super().__init__()
        set_prop(self, "card", "flat")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(3)
        to = item.get("to") or ""
        lay.addWidget(label(f"{item['name'] or 'Unnamed'}  ·  {to}", "small"))
        if channel == "email" and item.get("subject"):
            lay.addWidget(label(item["subject"], "h3", wrap=True))
        body = " ".join((item.get("body") or "").split())      # one compact paragraph
        if len(body) > 170:
            body = body[:167].rstrip() + "…"
        lay.addWidget(label(body, None, wrap=True))


class EnqueueDialog(StyledDialog):
    planned = Signal(dict)      # test hook: last plan received

    def __init__(self, ctx, lead_ids: list[int], parent: QWidget | None = None, channel: str | None = None,
                 allow_resend: bool = False) -> None:
        n = len(lead_ids)
        super().__init__(parent, "Add to outreach queue",
                         f"{n:,} lead{'s' if n != 1 else ''} selected. Messages are written now, so what you see "
                         "here is exactly what will be sent.", "send", width=640)
        self.ctx = ctx
        self.lead_ids = [int(i) for i in lead_ids]
        self.allow_resend = bool(allow_resend)   # the user chose to message already-contacted leads again
        self.plan: dict[str, Any] | None = None
        self._token = 0
        self._busy = False
        self.result_counts: dict[str, int] | None = None

        # channel + template
        self.channel_seg = Segmented([("whatsapp", "WhatsApp"), ("email", "Email")], channel or "whatsapp")
        self.template = QComboBox()
        self.template.setMinimumWidth(220)
        row = QWidget()
        rl = hbox(self.channel_seg, self.template, spacing=10)
        rl.addStretch(1)
        row.setLayout(rl)
        self.content.addWidget(row)
        self.subject = QLineEdit()
        self.subject.setPlaceholderText("Email subject")
        self.content.addWidget(self.subject)
        self.body = QPlainTextEdit()
        self.body.setFixedHeight(104)
        self.body.setPlaceholderText("Write your message. Merge tags: {name} {first_name} {city} {niche} "
                                     "{my_name} {my_signature}")
        self.content.addWidget(self.body)
        self.campaign = QLineEdit()
        self.campaign.setPlaceholderText("Campaign name (optional), e.g. Pune dentists, September")
        self.content.addWidget(self.campaign)

        self.content.addWidget(label("Preview", "section"))
        self.previews = QVBoxLayout()
        self.previews.setSpacing(6)
        self.content.addLayout(self.previews)
        self.summary = label("", "h3", wrap=True)
        self.content.addWidget(self.summary)
        self.skips = QVBoxLayout()
        self.skips.setSpacing(2)
        self.content.addLayout(self.skips)

        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = button("Add to queue", "send", "primary")
        self.ok_btn.clicked.connect(self._accept)
        self.buttons.addWidget(cancel)
        self.buttons.addWidget(self.ok_btn)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self.recompute)
        self.channel_seg.changed.connect(self._channel_changed)
        self.template.currentIndexChanged.connect(self._template_changed)
        self.body.textChanged.connect(self._debounce.start)
        self.subject.textChanged.connect(self._debounce.start)
        self._fill_templates()
        self._channel_changed(self.channel_seg.value() or "whatsapp")

    @property
    def channel(self) -> str:
        return self.channel_seg.value() or "whatsapp"

    # ---- template plumbing ----
    def _fill_templates(self) -> None:
        self.template.blockSignals(True)
        self.template.clear()
        self.template.addItem("Custom message", CUSTOM)
        for t in self.ctx.repo.list_templates(self.channel):
            self.template.addItem(t["name"], t["id"])
        self.template.setCurrentIndex(1 if self.template.count() > 1 else 0)
        self.template.blockSignals(False)

    def _channel_changed(self, _ch: str) -> None:
        self._fill_templates()
        self.subject.setVisible(self.channel == "email")
        self._template_changed()

    def _template_changed(self, *_a) -> None:
        tid = self.template.currentData()
        self.body.blockSignals(True)
        self.subject.blockSignals(True)
        if tid != CUSTOM and tid is not None:
            t = self.ctx.repo.get_template(tid)
            if t is not None:
                self.body.setPlainText(t["body"] or "")
                self.subject.setText(t["subject"] or "")
        self.body.blockSignals(False)
        self.subject.blockSignals(False)
        self.recompute()

    # ---- plan (dry run on a worker) ----
    def recompute(self) -> None:
        self._debounce.stop()
        self._token += 1
        token = self._token
        ch, body, subject = self.channel, self.body.toPlainText(), self.subject.text()
        self.ok_btn.setEnabled(False)
        self.ctx.run(queue_view.plan_enqueue, self.ctx.repo, self.lead_ids, ch, self.allow_resend, 3, body, subject,
                     on_result=lambda plan, t=token: self._got_plan(t, plan),
                     on_error=lambda msg: self.summary.setText(msg))

    def _got_plan(self, token: int, plan: dict[str, Any]) -> None:
        if token != self._token:
            return
        self.plan = plan
        self._render(plan)
        self.planned.emit(plan)

    def _clear(self, lay: QVBoxLayout) -> None:
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def _render(self, plan: dict[str, Any]) -> None:
        c = plan["counts"]
        self._clear(self.previews)
        for item in plan["preview"]:
            self.previews.addWidget(_PreviewCard(item, self.channel))
        if not plan["preview"]:
            self.previews.addWidget(label("No lead can be messaged on this channel, so there is nothing to preview.",
                                          "muted", wrap=True))
        q = c["queued"]
        skipped = c["total"] - q
        text = f"{q:,} message{'s' if q != 1 else ''} will be queued"
        if skipped:
            text += f"  ·  {skipped:,} skipped"
        self.summary.setText(text)
        self._clear(self.skips)
        for _key, n, why in queue_view.skip_lines(c):
            self.skips.addWidget(label(f"{n:,} {why}", "small"))
        has_body = bool(self.body.toPlainText().strip())
        self.ok_btn.setEnabled(q > 0 and has_body)
        self.ok_btn.setText(f"Add {q:,} to queue" if q else "Add to queue")
        if not has_body:
            self.skips.addWidget(label("Write a message to continue.", "small"))
        QTimer.singleShot(0, self._fit)

    def _fit(self) -> None:
        """Grow/shrink with the preview so wrapped text is never clipped."""
        lay = self.layout()
        if lay is not None:
            lay.activate()
        self.adjustSize()

    # ---- accept ----
    def _accept(self) -> None:
        if self._busy or not self.plan:
            return
        self._busy = True
        self.ok_btn.setEnabled(False)
        ch = self.channel
        tid = self.template.currentData()
        tid = None if tid == CUSTOM else tid
        body, subject = self.body.toPlainText(), self.subject.text()
        name = self.campaign.text().strip()
        ids = list(self.plan["eligible"]) or self.lead_ids
        from ..runtime import active_project
        pid = active_project(self.ctx)

        def job(repo) -> dict[str, int]:
            cid = None
            project = pid
            if project is None and ids:
                first = repo.get_lead(ids[0])
                project = first["project_id"] if first is not None else None
            if name:
                cid = repo.create_campaign(name, ch, tid, project, "active")
            return outreach.enqueue(repo, self.lead_ids, ch, template_id=tid, body=body, subject=subject,
                                    campaign_id=cid, project_id=project, allow_resend=self.allow_resend)

        def done(counts: dict[str, int]) -> None:
            self.result_counts = counts
            self.accept()

        def fail(msg: str) -> None:
            self._busy = False
            self.ok_btn.setEnabled(True)
            self.summary.setText(msg)
        self.ctx.run(job, self.ctx.repo, on_result=done, on_error=fail)

    @staticmethod
    def open_for(ctx, lead_ids: list[int], parent: QWidget | None = None) -> "EnqueueDialog":
        return EnqueueDialog(ctx, lead_ids, parent or getattr(ctx, "window", None))

