"""Persistent banners on the Outreach page: 'sending was paused' (with a one-click resume) and 'messages need review',
plus the review dialog where the user decides what happened to an interrupted / unconfirmed message."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFrame, QHBoxLayout, QHeaderView, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ...services import outreach, queue_view
from ...services.phone import display_phone
from .. import fmt
from .base import button, label, set_prop
from .dialogs import StyledDialog

CHANNEL_NAME = {"whatsapp": "WhatsApp", "email": "Email"}


class PausedBanner(QFrame):
    """'WhatsApp sending was paused: <reason>' shown until the user resumes or dismisses it. Survives a restart
    (it is drawn from the persisted run state, not from memory)."""
    resumeRequested = Signal(str)       # channel
    dismissed = Signal(str)

    def __init__(self, channel: str) -> None:
        super().__init__()
        self.channel = channel
        set_prop(self, "notice", "danger")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = label("", "h3", wrap=True)
        self.text = label("", None, wrap=True)
        col.addWidget(self.title)
        col.addWidget(self.text)
        lay.addLayout(col, 1)
        self.b_dismiss = button("Dismiss", None, None, "sm")
        self.b_resume = button("Fix, then resume", "play", "primary", "sm")
        self.b_dismiss.clicked.connect(lambda: self.dismissed.emit(self.channel))
        self.b_resume.clicked.connect(lambda: self.resumeRequested.emit(self.channel))
        lay.addWidget(self.b_dismiss, 0, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.b_resume, 0, Qt.AlignmentFlag.AlignTop)
        self.hide()

    def set_fault(self, fault: dict[str, Any] | None) -> None:
        if not fault:
            self.hide()
            return
        code = str(fault.get("code") or "")
        title, advice = outreach.PAUSE_INFO.get(code, ("Sending was paused", ""))
        if fault.get("state") == "interrupted":
            title = f"{CHANNEL_NAME[self.channel]} sending was interrupted"
            advice = "LeadOutreach closed while a run was active. Check the messages that need review, then start again."
        else:
            title = f"{CHANNEL_NAME[self.channel]} sending is paused: {title.lower()}"
        self.title.setText(title)
        msg = str(fault.get("message") or "")
        self.text.setText(msg if msg and msg != title else advice)
        self.b_resume.setText("Resume" if code not in ("logged_out", "auth_failed", "account_disconnected")
                              else "Fixed, resume")
        self.show()


class ReviewBanner(QFrame):
    """'N messages need your review' - interrupted or unconfirmed sends that LeadOutreach will never retry by itself."""
    reviewRequested = Signal()

    def __init__(self) -> None:
        super().__init__()
        set_prop(self, "notice", "warning")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = label("", "h3", wrap=True)
        self.text = label("LeadOutreach closed, lost the connection or did not get a confirmation while sending "
                          "these, so it cannot tell whether they were delivered. They are NOT retried "
                          "automatically (that could message someone twice). Check the chat or your Sent folder, "
                          "then tell LeadOutreach what happened.", None, wrap=True)
        col.addWidget(self.title)
        col.addWidget(self.text)
        lay.addLayout(col, 1)
        self.b_review = button("Review", "eye", "primary", "sm")
        self.b_review.clicked.connect(self.reviewRequested)
        lay.addWidget(self.b_review, 0, Qt.AlignmentFlag.AlignTop)
        self.hide()

    def set_count(self, n: int) -> None:
        self.setVisible(n > 0)
        self.title.setText(f"{n:,} message{'s' if n != 1 else ''} need your review")


class ReviewDialog(StyledDialog):
    """Decide what happened to each 'needs_review' message: it WAS sent / it was NOT sent (retry) / drop it."""
    resolved = Signal(int)

    def __init__(self, ctx, channel: str | None = None, focus_ids: list[int] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent or getattr(ctx, "window", None), "Messages that need review",
                         "Open the chat or your Sent folder and check each one. LeadOutreach will not send any of them "
                         "again until you decide.", "eye", "warning", width=760)
        self.ctx, self.channel = ctx, channel
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Lead", "To", "Channel", "When", "What happened"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(40)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(220)
        self.table.setMaximumHeight(320)
        self.content.addWidget(self.table)
        self.note = label("", "small", wrap=True)
        self.content.addWidget(self.note)
        self.b_close = button("Close")
        self.b_close.clicked.connect(self.accept)
        self.b_skip = button("Drop it", "x")
        self.b_retry = button("It was NOT sent - retry", "rotate-ccw")
        self.b_sent = button("It WAS sent", "check", "primary")
        for b in (self.b_close, self.b_skip, self.b_retry, self.b_sent):
            self.buttons.addWidget(b)
        self.b_sent.clicked.connect(lambda: self._resolve("delivered"))
        self.b_retry.clicked.connect(lambda: self._resolve("retry"))
        self.b_skip.clicked.connect(lambda: self._resolve("skip"))
        self.table.itemSelectionChanged.connect(self._sel)
        self._focus = [int(i) for i in (focus_ids or [])]
        self.reload()

    def reload(self) -> None:
        rows = queue_view.query_queue(self.ctx.repo, self.channel, ["needs_review"], None, None, "", 500, 0)
        self.rows = list(rows)
        self.table.setRowCount(len(rows))
        for r, q in enumerate(rows):
            to = (display_phone(q["phone_norm"] or "", self.ctx.country_code) if q["channel"] == "whatsapp"
                  else (q["lead_email"] or ""))
            vals = (q["lead_name"] or "(deleted lead)", to, CHANNEL_NAME.get(q["channel"], q["channel"]),
                    fmt.ago(q["updated_at"]), _why(q))
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setData(Qt.ItemDataRole.UserRole, q["id"])
                self.table.setItem(r, c, it)
        if self._focus:
            for r, q in enumerate(rows):
                if q["id"] in self._focus:
                    self.table.selectRow(r)
        self.note.setText("Nothing left to review." if not rows else "")
        self._sel()

    def selected_ids(self) -> list[int]:
        return sorted({self.table.item(i.row(), 0).data(Qt.ItemDataRole.UserRole) for i in self.table.selectedIndexes()})

    def _sel(self) -> None:
        n = len(self.selected_ids())
        for b in (self.b_sent, self.b_retry, self.b_skip):
            b.setEnabled(n > 0)

    def _resolve(self, how: str) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        n = queue_view.resolve_review(self.ctx.repo, ids, how)
        self.resolved.emit(n)
        try:
            self.ctx.leadsChanged.emit()
        except Exception:  # noqa: BLE001
            pass
        self.reload()


def _why(q: Any) -> str:
    from ...services.reasons import reason_text
    return reason_text(q["error_code"], q["error"])
