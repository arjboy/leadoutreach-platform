"""'We've already reached out to N of these M leads' - the already-outreached warning (Milestone O item 12).

A table of every already-contacted lead (ALL prior contact, regardless of the history window, with how long ago).
The checkbox means "REMOVE from this queue"; everything starts checked (safe default). Actions: Select all / Clear all /
per-row toggling, then "Remove selected & continue", "Keep all & send again" or Cancel. A live line shows how many
leads will be added."""
from __future__ import annotations

from typing import Any, Sequence

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QRectF, QSize, Qt
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHeaderView, QStyledItemDelegate, QTableView, QWidget)

from ...services import history_check
from ...services.history_check import PriorContact, RemovalPlan
from ...services.phone import display_phone
from .. import fmt, icons, theme
from .base import button, hbox, label
from .dialogs import StyledDialog

COLS = ("Remove", "Lead", "Phone / email", "Channel", "Last contacted", "Account", "Campaign")
WIDTHS = (64, 0, 150, 84, 140, 110, 150)
CHANNEL_NAME = {"whatsapp": "WhatsApp", "email": "Email"}


class PriorModel(QAbstractTableModel):
    def __init__(self, plan: RemovalPlan, cc: str = "91") -> None:
        super().__init__()
        self.plan, self.cc = plan, cc

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.plan.contacted)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLS[section]
        return None

    def contact(self, row: int) -> PriorContact:
        return self.plan.contacted[row]

    def when_text(self, c: PriorContact) -> str:
        d = history_check.ago_text(c.days_ago)
        extra = f"  ·  {c.times}×" if c.times > 1 else ""
        return f"{d}{extra}"

    def target_text(self, c: PriorContact) -> str:
        return display_phone(c.target, self.cc) if c.channel == "whatsapp" and c.target.isdigit() else c.target

    def flags(self, index):  # noqa: N802
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        return f | Qt.ItemFlag.ItemIsUserCheckable if index.column() == 0 else f

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        c = self.contact(index.row())
        col = index.column()
        if col == 0 and role == Qt.ItemDataRole.CheckStateRole:
            return Qt.CheckState.Checked if self.plan.remove.get(c.lead_id) else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            return ("", c.name, self.target_text(c), CHANNEL_NAME.get(c.channel, c.channel), self.when_text(c),
                    c.account or "-", c.campaign or "-")[col]
        if role == Qt.ItemDataRole.ToolTipRole and col == 4:
            return f"{c.last_ts} UTC" + ("  (inside the contact-history window)" if c.within_window else
                                         "  (older than the contact-history window)")
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):  # noqa: N802
        if index.column() == 0 and role == Qt.ItemDataRole.CheckStateRole:
            c = self.contact(index.row())
            self.plan.toggle(c.lead_id, Qt.CheckState(value) == Qt.CheckState.Checked)
            self.dataChanged.emit(index, index)
            return True
        return False

    def refresh(self) -> None:
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, 0))


class RowDelegate(QStyledItemDelegate):
    ROW_H = 44

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(100, self.ROW_H)

    def paint(self, p: QPainter, option, index) -> None:
        model: PriorModel = index.model()
        c = model.contact(index.row())
        rect = QRectF(option.rect)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(rect, theme.c("hover") if index.row() % 2 else theme.c("surface"))
        p.setPen(QPen(theme.c("divider"), 1))
        p.drawLine(rect.bottomLeft(), rect.bottomRight())
        col = index.column()
        if col == 0:
            on = bool(model.plan.remove.get(c.lead_id))
            box = QRectF(rect.center().x() - 9, rect.center().y() - 9, 18, 18)
            p.setPen(QPen(theme.c("accent" if on else "border_strong"), 1.3))
            p.setBrush(theme.c("accent" if on else "surface"))
            p.drawRoundedRect(box, 5, 5)
            if on:
                p.drawPixmap(int(box.x() + 2), int(box.y() + 2), icons.pixmap("check", "on_accent", 14, 2.6))
        else:
            text = index.data(Qt.ItemDataRole.DisplayRole) or ""
            f = theme.font("body_strong" if col == 1 else "body")
            key = "text" if col == 1 else "text_muted"
            if col == 4 and c.within_window:
                key = "warning"
            p.setFont(f)
            p.setPen(theme.c(key))
            r = rect.adjusted(10, 0, -8, 0)
            p.drawText(r, Qt.AlignmentFlag.AlignVCenter,
                       QFontMetrics(f).elidedText(text, Qt.TextElideMode.ElideRight, int(r.width())))
        p.restore()

    def editorEvent(self, event, model, option, index) -> bool:  # noqa: N802
        if index.column() == 0 and event.type() == QEvent.Type.MouseButtonRelease:
            cur = model.data(index, Qt.ItemDataRole.CheckStateRole)
            new = Qt.CheckState.Unchecked if cur == Qt.CheckState.Checked else Qt.CheckState.Checked
            return model.setData(index, new, Qt.ItemDataRole.CheckStateRole)
        return False


class HistoryWarningDialog(StyledDialog):
    """Result: ``action`` in {'remove', 'keep_all', None (cancelled)}; ``lead_ids`` = what to queue;
    ``allow_resend`` = the explicit override for already-contacted leads that were kept."""

    def __init__(self, ctx, plan: RemovalPlan, lead_ids: Sequence[int], parent: QWidget | None = None,
                 continue_text: str = "Remove selected & continue") -> None:
        super().__init__(parent or getattr(ctx, "window", None), plan.headline(),
                         "Ticked leads are REMOVED from this queue (the safe default). Untick a lead to message "
                         "them again. The list shows every earlier contact, on any channel, project or account.",
                         "alert", "warning", width=1020)
        self.ctx, self.plan = ctx, plan
        self.all_ids = [int(i) for i in lead_ids]
        self.action: str | None = None
        self.lead_ids: list[int] = list(self.all_ids)
        self.allow_resend = False
        self.model = PriorModel(plan, ctx.country_code)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegate(RowDelegate(self.table))
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(RowDelegate.ROW_H)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setSectionsClickable(False)
        for i, w in enumerate(WIDTHS):
            if w:
                hh.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
                self.table.setColumnWidth(i, w)
            else:
                hh.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(min(330, 46 + RowDelegate.ROW_H * max(3, min(6, len(plan.contacted)))))
        self.table.setMaximumHeight(380)
        # toolbar
        self.b_all = button("Select all", "check-circle", None, "sm")
        self.b_none = button("Clear all", "x-circle", None, "sm")
        self.live = label("", "h3")
        bar = hbox(self.b_all, self.b_none, "stretch", self.live, spacing=8)
        self.content.addLayout(bar)
        self.content.addWidget(self.table)
        self.b_all.clicked.connect(lambda: self._set_all(True))
        self.b_none.clicked.connect(lambda: self._set_all(False))
        self.model.dataChanged.connect(lambda *_: self._update())
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.b_keep = button("Keep all && send again", "send")
        self.b_keep.clicked.connect(self._keep_all)
        self.b_remove = button(continue_text.replace("&", "&&"), "arrow-right", "primary")
        self.b_remove.clicked.connect(self._remove)
        self.buttons.insertWidget(1, cancel)
        self.buttons.addWidget(self.b_keep)
        self.buttons.addWidget(self.b_remove)
        self._update()

    def _set_all(self, on: bool) -> None:
        (self.plan.select_all if on else self.plan.clear_all)()
        self.model.refresh()
        self._update()

    def _update(self) -> None:
        self.live.setText(self.plan.live_count())
        self.b_remove.setEnabled(self.plan.n_kept > 0)

    def _remove(self) -> None:
        self.lead_ids, self.allow_resend = self.plan.remove_selected_and_continue(self.all_ids)
        self.action = "remove"
        self.accept()

    def _keep_all(self) -> None:
        self.lead_ids, self.allow_resend = RemovalPlan.keep_all_and_send_again(self.all_ids)
        self.action = "keep_all"
        self.accept()


def check_before_queueing(ctx, lead_ids: Sequence[int], parent: QWidget | None = None,
                          continue_text: str = "Remove selected & continue") -> tuple[list[int], bool] | None:
    """Run the already-outreached check. Returns (lead ids to queue, allow_resend), or None if the user cancelled.
    No dialog (and no override) when none of the leads was contacted before."""
    ids = [int(i) for i in lead_ids]
    plan = history_check.build_plan(ctx.repo, ids)
    if plan is None:
        return ids, False
    dlg = HistoryWarningDialog(ctx, plan, ids, parent, continue_text)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return dlg.lead_ids, dlg.allow_resend
