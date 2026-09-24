"""Kanban column: lazily paged card model, card delegate and drag & drop between columns."""
from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import (QAbstractListModel, QMimeData, QModelIndex, QRectF, QSize, Qt, Signal)
from PySide6.QtGui import QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractItemView, QFrame, QHBoxLayout, QListView, QStyledItemDelegate, QVBoxLayout, QWidget

from ...services import kanban
from .. import fmt, icons, theme
from .badge import paint_pill
from .base import label

MIME = "application/x-leadgen-lead-ids"
CARD_H = 92
GAP = 8


class ColumnModel(QAbstractListModel):
    countChanged = Signal(int)

    def __init__(self, repo, pipeline: str) -> None:
        super().__init__()
        self.repo, self.pipeline = repo, pipeline
        self.filters: dict[str, Any] = {}
        self.rows: list[Any] = []
        self.total = 0
        self.dropped = None      # callback(ids, from_pipeline_or_none, target_pipeline)

    def reload(self, filters: dict[str, Any] | None = None) -> None:
        if filters is not None:
            self.filters = filters
        self.beginResetModel()
        self.total = kanban.column_count(self.repo, self.pipeline, self.filters)
        self.rows = list(kanban.fetch_column(self.repo, self.pipeline, self.filters, kanban.PAGE, 0))
        self.endResetModel()
        self.countChanged.emit(self.total)

    def set_total(self, n: int) -> None:
        self.total = n

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def canFetchMore(self, parent=QModelIndex()) -> bool:  # noqa: N802
        return not parent.isValid() and len(self.rows) < self.total

    def fetchMore(self, parent=QModelIndex()) -> None:  # noqa: N802
        more = kanban.fetch_column(self.repo, self.pipeline, self.filters, kanban.PAGE, len(self.rows))
        if not more:
            self.total = len(self.rows)
            return
        self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows) + len(more) - 1)
        self.rows.extend(more)
        self.endInsertRows()

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        r = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return r["name"]
        if role == Qt.ItemDataRole.UserRole:
            return r["id"]
        return None

    # ---- drag & drop ------------------------------------------------------------------------
    def flags(self, index: QModelIndex):
        f = super().flags(index)
        if index.isValid():
            return f | Qt.ItemFlag.ItemIsDragEnabled
        return f | Qt.ItemFlag.ItemIsDropEnabled

    def supportedDropActions(self):  # noqa: N802
        return Qt.DropAction.MoveAction

    def supportedDragActions(self):  # noqa: N802
        return Qt.DropAction.MoveAction

    def mimeTypes(self):  # noqa: N802
        return [MIME]

    def mimeData(self, indexes):  # noqa: N802
        ids = [self.rows[i.row()]["id"] for i in indexes if i.isValid() and i.row() < len(self.rows)]
        md = QMimeData()
        md.setData(MIME, json.dumps({"ids": ids, "from": self.pipeline}).encode())
        return md

    def canDropMimeData(self, data, action, row, column, parent) -> bool:  # noqa: N802
        return data.hasFormat(MIME)

    def dropMimeData(self, data, action, row, column, parent) -> bool:  # noqa: N802
        if not data.hasFormat(MIME):
            return False
        try:
            d = json.loads(bytes(data.data(MIME)).decode())
            ids = [int(i) for i in d["ids"]]
            src = str(d.get("from") or "")
        except (ValueError, KeyError, TypeError):
            return False
        if self.dropped is not None and ids and src != self.pipeline:
            self.dropped(ids, src, self.pipeline)
        return False        # never let Qt remove the source rows itself; the board reloads both columns

    def remove_ids(self, ids: set[int]) -> None:
        keep = [r for r in self.rows if r["id"] not in ids]
        removed = len(self.rows) - len(keep)
        if not removed:
            return
        self.beginResetModel()
        self.rows = keep
        self.total = max(0, self.total - removed)
        self.endResetModel()
        self.countChanged.emit(self.total)


class CardDelegate(QStyledItemDelegate):
    def __init__(self, view: "ColumnView") -> None:
        super().__init__(view)
        self.view = view
        self._for = None
        self._f: dict[str, Any] = {}

    def _fonts(self) -> dict[str, Any]:
        name = theme.current_name()
        if self._for != name:
            strong, small, cap = theme.font("body_strong"), theme.font("small"), theme.font("caption")
            self._f = {"strong": strong, "small": small, "cap": cap, "fm_strong": QFontMetrics(strong),
                       "fm_small": QFontMetrics(small), "fm_cap": QFontMetrics(cap)}
            self._for = name
        return self._f

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(200, CARD_H + GAP)

    def paint(self, p: QPainter, option, index) -> None:
        m: ColumnModel = index.model()
        if index.row() >= len(m.rows):
            return
        r = m.rows[index.row()]
        f = self._fonts()
        outer = QRectF(option.rect)
        card = QRectF(outer.x() + 2, outer.y() + 1, outer.width() - 4, outer.height() - GAP)
        selected = self.view.selectionModel().isSelected(index)
        hover = index.row() == self.view.hover_row
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(card, 10, 10)
        p.fillPath(path, theme.c("selection") if selected else theme.c("hover") if hover else theme.c("surface"))
        p.setPen(QPen(theme.c("accent") if selected else theme.c("border_strong") if hover else theme.c("border"), 1))
        p.drawPath(path)
        x, right = card.x() + 12, card.right() - 12
        w = int(right - x)
        p.setFont(f["strong"])
        p.setPen(theme.c("text"))
        p.drawText(QRectF(x, card.y() + 10, w, 22), Qt.AlignmentFlag.AlignVCenter,
                   f["fm_strong"].elidedText(r["name"] or "Unnamed", Qt.TextElideMode.ElideRight, w))
        score = r["score"] or ""
        narrow = w < 165            # 1100px window: five columns are tight, so the score pill moves to the footer
        pw = 0
        if score:
            from .badge import pill_width, role_for
            pw = pill_width(score)
        p.setFont(f["small"])
        p.setPen(theme.c("text_muted"))
        sub = " · ".join(v for v in (r["city"], r["niche"]) if v) or "No location"
        sw = w - (pw + 8 if pw and not narrow else 0)
        p.drawText(QRectF(x, card.y() + 34, sw, 18), Qt.AlignmentFlag.AlignVCenter,
                   f["fm_small"].elidedText(sub, Qt.TextElideMode.ElideRight, int(sw)))
        # footer: last contacted (left) + channel icons (right)
        cy = card.bottom() - 18
        if score and not narrow:
            paint_pill(p, right - pw, card.y() + 43, score, role_for("score", score))
        p.setFont(f["cap"])
        p.setPen(theme.c("text_faint"))
        lc = r["last_contacted"]
        if narrow:
            if score:
                paint_pill(p, x, cy, score, role_for("score", score))
        else:
            p.drawText(QRectF(x, cy - 9, w - 50, 18), Qt.AlignmentFlag.AlignVCenter,
                       f"Contacted {fmt.ago(lc)}" if lc else "Not contacted yet")
        icon_list = [(bool(r["email"]), bool(r["em_sent"]), "mail"),
                     (bool(r["phone_norm"]), bool(r["wa_sent"]), "message")]
        icon_list = [t for t in icon_list if t[0]]
        room = int(right - (x + (pw + 8 if narrow and pw else 0)))
        while icon_list and 22 * len(icon_list) - 6 > room:      # drop icons (unsent first) rather than overlap
            drop = next((i for i, t in enumerate(icon_list) if not t[1]), len(icon_list) - 1)
            icon_list.pop(drop)
        ix = right - 16
        for _has, sent, icon in icon_list:
            p.drawPixmap(int(ix), int(cy - 7), icons.pixmap(icon, "success" if sent else "text_faint", 14))
            ix -= 22
        p.restore()


class ColumnView(QListView):
    doubleClickedLead = Signal(int)

    def __init__(self, model: ColumnModel) -> None:
        super().__init__()
        self.hover_row = -1
        self.setModel(model)
        self.setItemDelegate(CardDelegate(self))
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setProperty("kanban", True)
        self._drop_hint = False
        self.doubleClicked.connect(lambda i: self.doubleClickedLead.emit(int(i.data(Qt.ItemDataRole.UserRole))))

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        i = self.indexAt(e.position().toPoint())
        row = i.row() if i.isValid() else -1
        if row != self.hover_row:
            self.hover_row = row
            self.viewport().update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        self.hover_row = -1
        self.viewport().update()
        super().leaveEvent(e)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasFormat(MIME):
            self._drop_hint = True
            self.viewport().update()
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()

    def dragLeaveEvent(self, e) -> None:  # noqa: N802
        self._drop_hint = False
        self.viewport().update()
        super().dragLeaveEvent(e)

    def dropEvent(self, e) -> None:  # noqa: N802
        self._drop_hint = False
        self.viewport().update()
        if e.mimeData().hasFormat(MIME):
            self.model().dropMimeData(e.mimeData(), e.proposedAction(), -1, 0, QModelIndex())
            e.acceptProposedAction()
        else:
            e.ignore()

    def paintEvent(self, e) -> None:  # noqa: N802
        super().paintEvent(e)
        m = self.model()
        if self._drop_hint or m.rowCount() == 0:
            p = QPainter(self.viewport())
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            r = QRectF(self.viewport().rect()).adjusted(2, 2, -2, -2)
            if m.rowCount() == 0:
                r.setHeight(min(r.height(), CARD_H))
            pen = QPen(theme.c("accent") if self._drop_hint else theme.c("border_strong"), 1.4, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(theme.c("accent_soft") if self._drop_hint else Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 10, 10)
            p.setPen(theme.c("accent_text") if self._drop_hint else theme.c("text_faint"))
            p.setFont(theme.font("small"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Drop here" if self._drop_hint else "No leads")
            p.end()


class Column(QFrame):
    """Header (dot, title, count) + card list."""

    def __init__(self, repo, pipeline: str) -> None:
        super().__init__()
        self.pipeline = pipeline
        self.setObjectName("KanbanColumn")
        self.model = ColumnModel(repo, pipeline)
        self.view = ColumnView(self.model)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 6, 8)
        lay.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(4, 0, 4, 0)
        head.setSpacing(8)
        self.dot = QWidget()
        self.dot.setFixedSize(8, 8)
        self.title = label(pipeline, "h3")
        self.count = label("0", "small")
        head.addWidget(self.dot)
        head.addWidget(self.title)
        head.addWidget(self.count)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addWidget(self.view, 1)
        self.model.countChanged.connect(self._count)
        self.restyle()
        theme.on_change(lambda *_: self.restyle(), self)

    def _count(self, n: int) -> None:
        self.count.setText(f"{n:,}")

    def restyle(self) -> None:
        p = theme.palette()
        role = theme.PIPELINE_ROLE.get(self.pipeline, "neutral")
        self.dot.setStyleSheet(f"background: {p[role]}; border-radius: 4px;")
        self.setStyleSheet(f"QFrame#KanbanColumn {{ background: {p['surface_alt']}; border: 1px solid {p['border']};"
                           f" border-radius: 12px; }}")
        self.view.setStyleSheet("QListView { background: transparent; border: none; }")
