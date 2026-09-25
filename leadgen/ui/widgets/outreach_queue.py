"""Outreach queue: paged table model + delegate, status filters, bulk actions and the opt-out paste box."""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView, QPlainTextEdit,
                               QStyledItemDelegate, QTableView, QVBoxLayout, QWidget)

from ...services import outreach, queue_view
from ...services.phone import display_phone
from .. import fmt, icons, theme
from .badge import paint_pill
from .base import Card, FlowLayout, Segmented, button, label, set_prop
from .empty_state import EmptyState
from .topbar import SearchField

PAGE = 200
STATUS_ROLE = {"pending": "info", "sending": "warning", "sent": "success", "failed": "danger", "skipped": "neutral",
               "needs_review": "warning"}
STATUS_LABEL = {"pending": "Pending", "sending": "Sending", "sent": "Sent", "failed": "Failed", "skipped": "Skipped",
                "needs_review": "Needs review"}
FILTERS = (("all", "All"), ("pending", "Pending"), ("sending", "Sending"), ("sent", "Sent"), ("failed", "Failed"),
           ("skipped", "Skipped"),
           ("needs_review", "Review"))
# machine reasons written by the runner -> words
NOTES = {
    "opted_out": "Lead opted out", "suppressed": "On the do-not-contact list", "lead_deleted": "Lead was deleted",
    "bad_lead": "Marked as a bad contact", "lead_closed": "Lead already replied or closed",
    "no_phone": "No phone number", "no_email": "No email address", "empty_body": "Message is empty",
    "duplicate": "Duplicate of another message", "recently_contacted": "Contacted in the last 24 hours",
    "cancelled": "Cancelled", "invalid_number": "Not a WhatsApp number", "invalid_email": "Invalid email address",
    "pending_delivery": "Sent, delivery not confirmed yet", "not_confirmed": "Could not confirm the send",
    "timeout": "Timed out", "send_button_missing": "WhatsApp send button not found",
    "chat_open_timeout": "Chat did not open in time", "claimed_elsewhere": "Already being sent",
}
COLS = ("Lead", "Channel", "Status", "Campaign", "When", "Note")
WIDTHS = (250, 112, 104, 150, 96, 0)


def note_text(err: str | None, code: str | None = None) -> str:
    from ...services.reasons import reason_text
    e = (err or "").strip()
    return NOTES.get(e) or reason_text(code, e)


class QueueModel(QAbstractTableModel):
    countChanged = Signal(int)

    def __init__(self, repo, country_code: Callable[[], str] = lambda: "91") -> None:
        super().__init__()
        self.repo = repo
        self.cc = country_code
        self.rows: list[Any] = []
        self.total = 0
        self.query: dict[str, Any] = {"channel": None, "statuses": None, "project_id": None, "campaign_id": None,
                                      "text": ""}

    def set_query(self, **kw: Any) -> None:
        self.query.update(kw)
        self.refresh(reset=True)

    def refresh(self, reset: bool = False) -> None:
        keep = PAGE if reset else max(PAGE, len(self.rows))
        q = self.query
        total = queue_view.count_queue(self.repo, q["channel"], q["statuses"], q["project_id"], q["campaign_id"],
                                       q["text"])
        rows = queue_view.query_queue(self.repo, q["channel"], q["statuses"], q["project_id"], q["campaign_id"],
                                      q["text"], keep, 0)
        self.beginResetModel()
        self.rows, self.total = list(rows), total
        self.endResetModel()
        self.countChanged.emit(total)

    # lazy paging -----------------------------------------------------------------------------
    def canFetchMore(self, parent=QModelIndex()) -> bool:  # noqa: N802
        return not parent.isValid() and len(self.rows) < self.total

    def fetchMore(self, parent=QModelIndex()) -> None:  # noqa: N802
        q = self.query
        more = queue_view.query_queue(self.repo, q["channel"], q["statuses"], q["project_id"], q["campaign_id"],
                                      q["text"], PAGE, len(self.rows))
        if not more:
            self.total = len(self.rows)
            return
        self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows) + len(more) - 1)
        self.rows.extend(more)
        self.endInsertRows()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLS[section]
        return None

    def item(self, row: int):
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def target(self, r) -> str:
        if r["channel"] == "email":
            return r["lead_email"] or ""
        return display_phone(r["phone_norm"] or "", self.cc())

    def when(self, r) -> str:
        if r["sent_at"]:
            return fmt.ago(r["sent_at"])
        if r["scheduled_at"]:
            return "Due " + fmt.short_date(r["scheduled_at"])
        return ""

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        r = self.item(index.row())
        if r is None:
            return None
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (r["lead_name"] or "(deleted lead)", r["channel"].capitalize(), STATUS_LABEL.get(r["status"], ""),
                    r["campaign_name"] or "", self.when(r), note_text(r["error"], r["error_code"]))[col]
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == 5 and r["error"]:
                return note_text(r["error"], r["error_code"])
            if col == 0:
                return (r["body"] or "")[:400]
        if role == Qt.ItemDataRole.UserRole:
            return r["id"]
        return None


class QueueDelegate(QStyledItemDelegate):
    ROW_H = 50

    def __init__(self, view: "QueueTable") -> None:
        super().__init__(view)
        self.view = view

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(100, self.ROW_H)

    def paint(self, p: QPainter, option, index) -> None:
        model: QueueModel = index.model()
        r = model.item(index.row())
        if r is None:
            return
        rect = QRectF(option.rect)
        selected = self.view.selectionModel().isSelected(index)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if selected:
            bg = theme.c("selection")
        elif index.row() == self.view.hover_row:
            bg = theme.c("hover")
        else:
            bg = theme.c("surface")
        p.fillRect(rect, bg)
        p.setPen(QPen(theme.c("divider"), 1))
        p.drawLine(rect.bottomLeft(), rect.bottomRight())
        col, cy = index.column(), rect.center().y()
        x, right = rect.x() + 12, rect.right() - 8
        w = int(right - x)
        if col == 0:
            f1, f2 = theme.font("body_strong"), theme.font("small")
            p.setFont(f1)
            p.setPen(theme.c("text"))
            p.drawText(QRectF(x, rect.y() + 7, w, 20), Qt.AlignmentFlag.AlignVCenter,
                       QFontMetrics(f1).elidedText(r["lead_name"] or "(deleted lead)", Qt.TextElideMode.ElideRight, w))
            p.setFont(f2)
            p.setPen(theme.c("text_faint"))
            p.drawText(QRectF(x, rect.y() + 27, w, 16), Qt.AlignmentFlag.AlignVCenter,
                       QFontMetrics(f2).elidedText(model.target(r), Qt.TextElideMode.ElideRight, w))
        elif col == 1:
            icon = "mail" if r["channel"] == "email" else "message"
            p.drawPixmap(int(x), int(cy - 8), icons.pixmap(icon, "text_muted", 16))
            p.setFont(theme.font("body"))
            p.setPen(theme.c("text_muted"))
            p.drawText(QRectF(x + 24, rect.y(), w - 24, rect.height()), Qt.AlignmentFlag.AlignVCenter,
                       "Email" if r["channel"] == "email" else "WhatsApp")
        elif col == 2:
            paint_pill(p, x, cy, STATUS_LABEL.get(r["status"], r["status"]), STATUS_ROLE.get(r["status"], "neutral"))
        elif col in (3, 4, 5):
            text = index.data(Qt.ItemDataRole.DisplayRole) or ""
            f = theme.font("body")
            role = "text_muted"
            if col == 5 and r["status"] == "failed":
                role = "danger"
            elif col == 5:
                role = "text_faint"
            p.setFont(f)
            p.setPen(theme.c(role))
            p.drawText(QRectF(x, rect.y(), w, rect.height()), Qt.AlignmentFlag.AlignVCenter,
                       QFontMetrics(f).elidedText(text, Qt.TextElideMode.ElideRight, w))
        p.restore()


class QueueTable(QTableView):
    def __init__(self, model: QueueModel) -> None:
        super().__init__()
        self.hover_row = -1
        self.setModel(model)
        self.setItemDelegate(QueueDelegate(self))
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(QueueDelegate.ROW_H)
        hh = self.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setStretchLastSection(False)
        hh.setSectionsClickable(False)
        for i, wd in enumerate(WIDTHS):
            if wd:
                hh.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
                self.setColumnWidth(i, wd)
            else:
                hh.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(600, 160)      # small hint: the table takes whatever height the page has left

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        row = self.rowAt(int(e.position().y()))
        if row != self.hover_row:
            self.hover_row = row
            self.viewport().update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        self.hover_row = -1
        self.viewport().update()
        super().leaveEvent(e)

    def selected_ids(self) -> list[int]:
        rows = sorted({i.row() for i in self.selectionModel().selectedRows()})
        m: QueueModel = self.model()
        return [m.rows[r]["id"] for r in rows if r < len(m.rows)]


class OptOutBox(Card):
    """Paste incoming STOP replies to suppress those numbers/emails."""
    applied = Signal(dict)

    def __init__(self, ctx) -> None:
        super().__init__("Paste STOP replies", "Copy replies from WhatsApp or your inbox. Anyone who asked to stop "
                         "goes on the do-not-contact list and their queued messages are cancelled.")
        self.ctx = ctx
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText("+91 98765 43210: STOP\nowner@example.com: please unsubscribe me")
        self.edit.setFixedHeight(84)
        self.add(self.edit)
        row = QHBoxLayout()
        self.result = label("", "small")
        self.btn = button("Mark as opted out", "ban", "danger", "sm")
        self.btn.clicked.connect(self.apply)
        row.addWidget(self.result, 1)
        row.addWidget(self.btn)
        self.add(row)

    def apply(self) -> None:
        text = self.edit.toPlainText()
        if not text.strip():
            self.result.setText("Paste at least one reply first.")
            return
        self.btn.setEnabled(False)
        cc = self.ctx.country_code
        self.ctx.run(queue_view.apply_stop_replies, self.ctx.repo, text, cc, on_result=self._done,
                     on_error=self._err)

    def _err(self, msg: str) -> None:
        self.btn.setEnabled(True)
        self.result.setText(msg)

    def _done(self, res: dict) -> None:
        self.btn.setEnabled(True)
        n = res["leads"] + res["added"]
        if n:
            self.result.setText(f"{n} opted out ({res['leads']} lead{'s' if res['leads'] != 1 else ''}, "
                                f"{res['added']} other number{'s' if res['added'] != 1 else ''}/email"
                                f"{'s' if res['added'] != 1 else ''}). {res['ignored']} line"
                                f"{'s' if res['ignored'] != 1 else ''} had no stop word and were ignored."
                                if res["ignored"] else f"{n} opted out.")
            self.edit.clear()
        else:
            self.result.setText("Nothing to do: no line had a stop word together with a phone number or email, "
                                "or they were already on the list.")
        self.applied.emit(res)


class QueuePanel(QWidget):
    """Filters + table + bulk actions for one channel."""
    changed = Signal()

    def __init__(self, ctx, channel: str) -> None:
        super().__init__()
        self.ctx = ctx
        self.channel = channel
        self.project_scope = True
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        bar_w = QWidget()
        bar = FlowLayout(bar_w, 8)          # wraps to a second row in narrow windows
        self.filter = Segmented(list(FILTERS), "all")
        self.filter.changed.connect(lambda _k: self._apply())
        bar.addWidget(self.filter)
        self.search = SearchField("Search queue")
        self.search.setFixedWidth(190)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self._apply)
        self.search.textChanged.connect(lambda _t: self._debounce.start())
        bar.addWidget(self.search)
        self.campaign = QComboBox()
        self.campaign.setMinimumWidth(150)
        self.campaign.currentIndexChanged.connect(lambda _i: self._apply())
        bar.addWidget(self.campaign)
        self.scope_btn = button("All projects", "target", None, "sm",
                                tooltip="Off: only the active project. On: every project.")
        self.scope_btn.setProperty("pill", True)
        self.scope_btn.setCheckable(True)
        self.scope_btn.toggled.connect(self._scope_toggled)
        bar.addWidget(self.scope_btn)
        lay.addWidget(bar_w)

        self.model = QueueModel(ctx.repo, lambda: ctx.country_code)
        self.table = QueueTable(self.model)
        self.table.setMinimumHeight(150)
        self.empty = EmptyState("Nothing queued yet", "Select leads on the Leads page and choose Outreach to add "
                                "them here.", kind="table", compact=True)
        holder = QFrame()
        set_prop(holder, "card", "flat")
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        self.nomatch = EmptyState("No matches", "Nothing in the queue matches these filters.", kind="search",
                                  compact=True)
        hl.addWidget(self.table)
        hl.addWidget(self.empty)
        hl.addWidget(self.nomatch)
        self.holder = holder
        lay.addWidget(holder, 1)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.count = label("", "small")
        foot.addWidget(self.count, 1)
        self.b_retry = button("Retry", "rotate-ccw", None, "sm")
        self.b_cancel = button("Cancel", "x", None, "sm", tooltip="Cancel pending messages")
        self.b_remove = button("Remove", "trash", None, "sm")
        self.b_optout = button("Mark as opted out", "ban", None, "sm")
        self.b_optbox = button("Paste STOP replies", "inbox", "ghost", "sm")
        for b, fn in ((self.b_retry, self.retry), (self.b_cancel, self.cancel), (self.b_remove, self.remove),
                      (self.b_optout, self.opt_out)):
            b.clicked.connect(fn)
            foot.addWidget(b)
        foot.addWidget(self.b_optbox)
        lay.addLayout(foot)
        self.optbox = OptOutBox(ctx)
        self.optbox.setVisible(False)
        self.optbox.applied.connect(lambda _r: (self.refresh(), self.changed.emit(), ctx.leadsChanged.emit()))
        self.b_optbox.clicked.connect(lambda: self.optbox.setVisible(not self.optbox.isVisible()))
        lay.addWidget(self.optbox)

        self.table.selectionModel().selectionChanged.connect(lambda *_: self._sel())
        self.model.countChanged.connect(lambda _n: self._update_state())
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(350)
        self._refresh_timer.timeout.connect(self.refresh)
        self._sel()
        self._apply()

    # ---- state ----
    def project_id(self) -> int | None:
        from ..runtime import active_project
        return active_project(self.ctx) if self.project_scope else None

    def set_project_scope(self, on: bool) -> None:
        self.project_scope = on
        self.scope_btn.blockSignals(True)
        self.scope_btn.setChecked(not on)
        self.scope_btn.blockSignals(False)
        self._apply()

    def _scope_toggled(self, all_projects: bool) -> None:
        self.set_project_scope(not all_projects)

    def set_campaign(self, campaign_id: int | None) -> None:
        self._load_campaigns()
        i = self.campaign.findData(campaign_id)
        self.campaign.setCurrentIndex(max(0, i))

    def _load_campaigns(self) -> None:
        cur = self.campaign.currentData()
        self.campaign.blockSignals(True)
        self.campaign.clear()
        self.campaign.addItem("All campaigns", None)
        pid = self.project_id()
        for c in self.ctx.repo.list_campaigns(pid):
            if c["channel"] == self.channel:
                self.campaign.addItem(c["name"], c["id"])
        i = self.campaign.findData(cur)
        self.campaign.setCurrentIndex(max(0, i))
        self.campaign.blockSignals(False)

    def _apply(self) -> None:
        self._load_campaigns()
        f = self.filter.value()
        self.model.set_query(channel=self.channel, statuses=None if f == "all" else [f], project_id=self.project_id(),
                             campaign_id=self.campaign.currentData(), text=self.search.text())
        self._update_counts()

    def refresh(self) -> None:
        sel = self.table.selected_ids()
        self.model.refresh()
        self._update_counts()
        if sel:
            m, sm = self.model, self.table.selectionModel()
            flag = sm.SelectionFlag.Select | sm.SelectionFlag.Rows
            sm.blockSignals(True)
            for r, row in enumerate(m.rows):
                if row["id"] in sel:
                    sm.select(m.index(r, 0), flag)
            sm.blockSignals(False)
        self._sel()

    def schedule_refresh(self) -> None:
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _update_counts(self) -> None:
        counts = queue_view.status_counts(self.ctx.repo, self.channel, self.project_id(),
                                          self.campaign.currentData())
        total = sum(counts.values())
        self.filter._buttons["all"].setText(f"All {total:,}" if total else "All")
        for k in ("pending", "sending", "sent", "failed", "skipped", "needs_review"):
            n = counts.get(k, 0)
            self.filter._buttons[k].setText(f"{STATUS_LABEL[k]} {n:,}" if n else STATUS_LABEL[k])
        self._counts = counts
        self.filter.setMinimumWidth(self.filter.sizeHint().width())

    def _update_state(self) -> None:
        n = self.model.total
        empty = n == 0
        filtered = self.filter.value() != "all" or bool(self.search.text().strip()) or             self.campaign.currentData() is not None
        self.table.setVisible(not empty)
        self.empty.setVisible(empty and not filtered)
        self.nomatch.setVisible(empty and filtered)
        self.count.setText(f"{n:,} message{'s' if n != 1 else ''}" if n else "")

    def _sel(self) -> None:
        ids = self.table.selected_ids()
        n = len(ids)
        for b in (self.b_retry, self.b_cancel, self.b_remove, self.b_optout):
            b.setEnabled(n > 0)
        if n:
            self.count.setText(f"{n:,} selected of {self.model.total:,}")
        else:
            self._update_state()

    # ---- actions ----
    def _run_bulk(self, fn: Callable[..., int], msg: str, *args: Any) -> None:
        ids = self.table.selected_ids()
        if not ids:
            return

        def done(n: int) -> None:
            self.ctx.toast(msg.format(n=n, s="" if n == 1 else "s"), "success" if n else "info")
            self.table.clearSelection()
            self.refresh()
            self.changed.emit()
            self.ctx.leadsChanged.emit()
        self.ctx.run(fn, self.ctx.repo, ids, *args, on_result=done)

    def retry(self) -> None:
        self._run_bulk(queue_view.retry_items, "{n} message{s} back in the queue")

    def cancel(self) -> None:
        self._run_bulk(queue_view.cancel_items, "{n} pending message{s} cancelled")

    def remove(self) -> None:
        from .dialogs import ConfirmDialog
        n = len(self.table.selected_ids())
        if n and ConfirmDialog.ask(self, f"Remove {n:,} message{'s' if n != 1 else ''}?",
                                   "They disappear from the queue and its history. Messages that are sending "
                                   "right now stay.", "Remove", danger=True):
            self._run_bulk(queue_view.remove_items, "{n} message{s} removed")

    def opt_out(self) -> None:
        ids = self.table.selected_ids()
        if not ids:
            return

        def job(repo, item_ids):
            n = 0
            for lid in queue_view.lead_ids_for_items(repo, item_ids):
                n += 1 if outreach.mark_opt_out(repo, lid, "opted out (marked in queue)") else 0
            return n

        def done(n: int) -> None:
            self.ctx.toast(f"{n} lead{'s' if n != 1 else ''} marked as opted out", "success")
            self.table.clearSelection()
            self.refresh()
            self.changed.emit()
            self.ctx.leadsChanged.emit()
        self.ctx.run(job, self.ctx.repo, ids, on_result=done)
