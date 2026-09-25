"""Leads table model + delegate.

Paging strategy (measured on 100k rows): ``repo.query_leads`` with LIMIT/OFFSET costs ~60 ms for
the first page and ~3.5 s at deep offsets because SQLite must sort and skip every earlier row.
So on every filter/sort change a worker thread takes a *snapshot of matching ids* in display
order (same WHERE as ``repo.count_leads``/``query_leads`` via ``repo._where``; ~190 ms for 100k,
off the UI thread), and rows are then fetched lazily in 100-row pages by primary key
(``WHERE id IN (...)``, ~2 ms) as the view scrolls. Only visible pages are ever loaded.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHeaderView, QStyledItemDelegate, QStyleOptionViewItem, QTableView

from ...db.repo import SORTABLE
from ...services.phone import display_phone
from .. import fmt, icons, theme
from ..widgets.base import plain_tip
from ..widgets.badge import paint_pill, paint_tag, role_for
from ..widgets.project import paint_project_chip

PAGE_SIZE = 100
MAX_PAGES = 40
LeadRole = Qt.ItemDataRole.UserRole + 1
IdRole = Qt.ItemDataRole.UserRole + 2
_TEXT_COLS = {"name", "city", "niche", "email", "website", "source", "phone", "phone_norm"}
PROJECT_COL = "project"


@dataclass
class Column:
    key: str
    title: str
    width: int
    sort: str | None = None
    default: bool = True


COLUMNS: list[Column] = [
    Column("sel", "", 44, None),
    Column("name", "Business", 260, "name"),
    Column("phone", "Phone", 150, "phone_norm"),
    Column("city", "City", 120, "city"),
    Column("niche", "Niche", 130, "niche"),
    Column("project", "Project", 190, "project_name", default=False),   # shown only in "All projects"
    Column("rating", "Rating", 104, "rating"),
    Column("score", "Score", 96, "score"),
    Column("pipeline", "Pipeline", 116, "pipeline"),
    Column("status", "Status", 96, "status", default=False),
    Column("tags", "Tags", 170, None),
    Column("website", "Website", 170, "website"),
    Column("email", "Email", 190, "email", default=False),
    Column("created_at", "Added", 96, "created_at"),
    Column("last_contacted", "Last contact", 110, "last_contacted", default=False),
]
COL_INDEX = {c.key: i for i, c in enumerate(COLUMNS)}


def sorted_ids(repo, filters: dict[str, Any] | None, sort: str = "created_at", direction: str = "desc") -> list[int]:
    """Ids of every lead matching ``filters`` in display order. Run this on a worker thread."""
    from ...db import repo as repo_mod

    where, params = repo._where(filters)
    col = sort if (sort in SORTABLE or sort == "project_name") else "created_at"
    d = "ASC" if str(direction).lower() == "asc" else "DESC"
    coll = " COLLATE NOCASE" if col in _TEXT_COLS or col == "project_name" else ""
    # follow the repo's FROM clause / column qualification if it joins other tables
    lead_from = getattr(repo_mod, "_LEAD_FROM", "FROM leads")
    expr = getattr(repo_mod, "SORT_SQL", {}).get(col, f"leads.{col}")
    sql = f"SELECT leads.id {lead_from}{where} ORDER BY ({expr} IS NULL), {expr}{coll} {d}, leads.id {d}"
    return [r[0] for r in repo.db.conn().execute(sql, params).fetchall()]


def fetch_rows(repo, ids: list[int]) -> dict[int, dict[str, Any]]:
    if not ids:
        return {}
    out: dict[int, dict[str, Any]] = {}
    conn = repo.db.conn()
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in conn.execute(
                "SELECT leads.*, p.name AS project_name, p.color AS project_color FROM leads "
                f"LEFT JOIN projects p ON p.id = leads.project_id WHERE leads.id IN ({','.join('?' * len(chunk))})",
                chunk):
            out[r["id"]] = dict(r)
    return out


class LeadsModel(QAbstractTableModel):
    loadingChanged = Signal(bool)
    checkedChanged = Signal(int)
    refreshed = Signal(int)

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.repo = ctx.repo
        self.filters: dict[str, Any] = {}
        self.sort_key = "created_at"
        self.sort_dir = "desc"
        self.ids: list[int] = []
        self._pages: OrderedDict[int, bool] = OrderedDict()
        self._rows: dict[int, dict[str, Any]] = {}
        self.checked: set[int] = set()
        self._gen = 0
        self.loading = False
        self.page_fetches = 0
        self.cc = ctx.country_code

    # ---- snapshot ---------------------------------------------------------
    def set_filters(self, filters: dict[str, Any]) -> None:
        self.filters = {k: v for k, v in filters.items() if v not in (None, "", [], ())}
        self.refresh()

    def refresh(self, sync: bool = False) -> None:
        self._gen += 1
        gen = self._gen
        self.loading = True
        self.loadingChanged.emit(True)
        filters = dict(self.filters)
        pid = self.ctx.active_project_id       # read on the UI thread; the worker only gets the number
        if pid is not None:
            filters["project_id"] = pid
        args = (self.repo, filters, self.sort_key, self.sort_dir)
        if sync:
            self._apply(gen, sorted_ids(*args))
        else:
            self.ctx.run(sorted_ids, *args, on_result=lambda ids, g=gen: self._apply(g, ids),
                         on_error=self._error)

    def _error(self, msg: str) -> None:
        self.loading = False
        self.loadingChanged.emit(False)
        self.ctx.toast(f"Could not load leads: {msg}", "danger")

    def _apply(self, gen: int, ids: list[int]) -> None:
        if gen != self._gen:
            return  # a newer query superseded this one
        self.beginResetModel()
        self.ids = ids
        self._pages.clear()
        self._rows.clear()
        self.cc = self.ctx.country_code
        live = set(ids)
        self.checked &= live
        self.endResetModel()
        self.loading = False
        self.loadingChanged.emit(False)
        self.checkedChanged.emit(len(self.checked))
        self.refreshed.emit(len(ids))

    # ---- paging -------------------------------------------------------------
    def _ensure(self, row: int) -> None:
        page = row // PAGE_SIZE
        if page in self._pages:
            self._pages.move_to_end(page)
            return
        ids = self.ids[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        self._rows.update(fetch_rows(self.repo, ids))
        self.page_fetches += 1
        self._pages[page] = True
        while len(self._pages) > MAX_PAGES:
            old, _ = self._pages.popitem(last=False)
            for i in self.ids[old * PAGE_SIZE:(old + 1) * PAGE_SIZE]:
                self._rows.pop(i, None)

    def lead_at(self, row: int) -> dict[str, Any] | None:
        if not 0 <= row < len(self.ids):
            return None
        self._ensure(row)
        return self._rows.get(self.ids[row])

    def row_of(self, lead_id: int) -> int:
        try:
            return self.ids.index(lead_id)
        except ValueError:
            return -1

    def patch(self, lead_id: int, fields: dict[str, Any]) -> None:
        if lead_id in self._rows:
            self._rows[lead_id].update(fields)
            r = self.row_of(lead_id)
            if r >= 0:
                self.dataChanged.emit(self.index(r, 0), self.index(r, len(COLUMNS) - 1))

    def cached_pages(self) -> int:
        return len(self._pages)

    # ---- Qt model API ------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.ids)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return COLUMNS[section].title
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def flags(self, index: QModelIndex):
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def display(self, lead: dict[str, Any], key: str) -> str:
        if key == "phone":
            return display_phone(lead.get("phone_norm") or "", self.cc) or (lead.get("phone") or "")
        if key == "rating":
            return fmt.rating(lead.get("rating"), lead.get("reviews"))
        if key == "website":
            return fmt.domain(lead.get("website"))
        if key in ("created_at", "last_contacted"):
            return fmt.ago(lead.get(key))
        if key == "tags":
            return lead.get("tags") or ""
        if key == "sel":
            return ""
        if key == "project":
            return lead.get("project_name") or ""
        v = lead.get(key)
        return "" if v is None else str(v)

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        lead = self.lead_at(index.row())
        if lead is None:
            return None
        key = COLUMNS[index.column()].key
        if role == Qt.ItemDataRole.DisplayRole:
            return self.display(lead, key)
        if role == LeadRole:
            return lead
        if role == IdRole:
            return lead["id"]
        if role == Qt.ItemDataRole.CheckStateRole and key == "sel":
            return Qt.CheckState.Checked if lead["id"] in self.checked else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.ToolTipRole and key in ("name", "website", "email", "tags"):
            return plain_tip(self.display(lead, key) if key != "name"
                             else f"{lead.get('name')}\n{lead.get('address') or ''}")
        return None

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        col = COLUMNS[column]
        if not col.sort:
            return
        self.sort_key = col.sort
        self.sort_dir = "asc" if order == Qt.SortOrder.AscendingOrder else "desc"
        self.refresh()

    # ---- selection ----------------------------------------------------------------
    def toggle(self, row: int) -> None:
        if not 0 <= row < len(self.ids):
            return
        i = self.ids[row]
        self.checked.symmetric_difference_update({i})
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, idx)
        self.checkedChanged.emit(len(self.checked))

    def set_checked(self, ids) -> None:
        self.checked = set(ids)
        if self.ids:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.ids) - 1, 0))
        self.checkedChanged.emit(len(self.checked))

    def check_all(self) -> None:
        self.set_checked(self.ids)

    def clear_checked(self) -> None:
        self.set_checked([])

    def checked_ids(self) -> list[int]:
        order = {i: n for n, i in enumerate(self.ids)}
        return sorted(self.checked, key=lambda i: order.get(i, 1 << 60))


class LeadDelegate(QStyledItemDelegate):
    ROW_H = 44

    def __init__(self, view: "LeadsView") -> None:
        super().__init__(view)
        self.view = view
        self._fonts_for = None
        self._f: dict[str, Any] = {}

    def _fonts(self) -> dict[str, Any]:
        """Per-theme font/metrics cache so painting a cell allocates nothing."""
        name = theme.current_name()
        if self._fonts_for != name:
            strong, body, small = theme.font("body_strong"), theme.font("body"), theme.font("small")
            tab = theme.tabular(theme.font("body"))
            self._f = {"strong": strong, "body": body, "small": small, "tab": tab,
                       "fm_strong": QFontMetrics(strong), "fm_body": QFontMetrics(body), "fm_tab": QFontMetrics(tab)}
            self._fonts_for = name
        return self._f

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(COLUMNS[index.column()].width, self.ROW_H)

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index) -> None:
        model: LeadsModel = index.model()
        lead = model.lead_at(index.row())
        f = self._fonts()
        r = QRectF(option.rect)
        key = COLUMNS[index.column()].key
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        checked = lead is not None and lead["id"] in model.checked
        if checked:
            bg = theme.c("selection")
        elif index.row() == self.view.hover_row:
            bg = theme.c("hover")
        else:
            bg = theme.c("surface")
        p.fillRect(r, bg)
        p.setPen(QPen(theme.c("divider"), 1))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        if lead is None:
            p.restore()
            return
        cy = r.center().y()
        x = r.x() + 12
        right = r.right() - 10
        if key == "sel":
            self._checkbox(p, QRectF(r.x() + 16, cy - 8, 16, 16), checked, index.row() == self.view.hover_row)
        elif key == "name":
            p.setFont(f["strong"])
            p.setPen(theme.c("text"))
            fm = f["fm_strong"]
            p.drawText(QRectF(x, r.y(), right - x, r.height()), Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(lead.get("name") or "Unnamed", Qt.TextElideMode.ElideRight, int(right - x)))
        elif key in ("score", "pipeline", "status"):
            v = lead.get(key) or ""
            if v:
                paint_pill(p, x, cy, v if key != "status" else v.capitalize(), role_for(key, v))
        elif key == "project":
            if lead.get("project_name"):
                paint_project_chip(p, x, cy, lead["project_name"], lead.get("project_color"), right - x)
            else:
                self._faint(p, x, r, "None")
        elif key == "tags":
            tx = x
            tags = [t for t in (lead.get("tags") or "").split(",") if t.strip()]
            for n, t in enumerate(tags):
                w = paint_tag(p, tx, cy, t.strip(), right - 26)
                if not w:
                    rest = len(tags) - n
                    p.setFont(theme.font("caption"))
                    p.setPen(theme.c("text_faint"))
                    p.drawText(QRectF(tx, r.y(), right - tx, r.height()), Qt.AlignmentFlag.AlignVCenter, f"+{rest}")
                    break
                tx += w + 4
        elif key == "rating":
            if lead.get("rating") is not None:
                pm = icons.pixmap("star-fill", "accent", 13, stroke=1.2)
                p.drawPixmap(int(x), int(cy - 7), pm)
                p.setFont(f["tab"])
                p.setPen(theme.c("text"))
                s = f"{lead['rating']:.1f}"
                p.drawText(QRectF(x + 18, r.y(), 30, r.height()), Qt.AlignmentFlag.AlignVCenter, s)
                if lead.get("reviews"):
                    p.setFont(f["small"])
                    p.setPen(theme.c("text_faint"))
                    p.drawText(QRectF(x + 44, r.y(), right - x - 44, r.height()), Qt.AlignmentFlag.AlignVCenter,
                               f"({lead['reviews']:,})")
            else:
                self._faint(p, x, r, "No rating")
        elif key == "website":
            dom = fmt.domain(lead.get("website"))
            if dom:
                p.setFont(f["body"])
                p.setPen(theme.c("text_muted"))
                fm = f["fm_body"]
                p.drawText(QRectF(x, r.y(), right - x, r.height()), Qt.AlignmentFlag.AlignVCenter,
                           fm.elidedText(dom, Qt.TextElideMode.ElideRight, int(right - x)))
            else:
                self._faint(p, x, r, "None")
        else:
            txt = model.display(lead, key)
            muted = key in ("created_at", "last_contacted", "email", "niche")
            p.setFont(f["tab"] if key == "phone" else f["body"])
            p.setPen(theme.c("text_muted" if muted else "text"))
            fm = f["fm_tab"] if key == "phone" else f["fm_body"]
            if txt:
                w = int(right - x)
                if fm.horizontalAdvance(txt) > w:
                    txt = fm.elidedText(txt, Qt.TextElideMode.ElideRight, w)
                p.drawText(QRectF(x, r.y(), right - x, r.height()), Qt.AlignmentFlag.AlignVCenter, txt)
            elif key not in ("created_at",):
                self._faint(p, x, r, "—")
        p.restore()

    def _faint(self, p: QPainter, x: float, r: QRectF, text: str) -> None:
        p.setFont(self._fonts()["small"])
        p.setPen(theme.c("text_faint"))
        p.drawText(QRectF(x, r.y(), r.right() - x, r.height()), Qt.AlignmentFlag.AlignVCenter, text)

    @staticmethod
    def _checkbox(p: QPainter, box: QRectF, on: bool, hover: bool) -> None:
        path = QPainterPath()
        path.addRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4.5, 4.5)
        if on:
            p.fillPath(path, theme.c("accent"))
            p.drawPixmap(int(box.x() + 2), int(box.y() + 2), icons.pixmap("check", "on_accent", 12, stroke=3))
        else:
            p.fillPath(path, theme.c("surface"))
            p.setPen(QPen(theme.c("accent") if hover else theme.c("border_strong"), 1.2))
            p.drawPath(path)


class LeadsHeader(QHeaderView):
    """Header with a tri-state select-all checkbox in section 0 and a custom sort arrow."""
    selectAllClicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.state = 0  # 0 none, 1 some, 2 all
        self.setSectionsClickable(True)
        self.setHighlightSections(False)
        self.setSortIndicatorShown(True)
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setMinimumSectionSize(40)
        self.setFixedHeight(38)

    def set_state(self, s: int) -> None:
        self.state = s
        self.viewport().update()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if self.logicalIndexAt(e.position().toPoint()) == 0:
            self.selectAllClicked.emit()
            return
        super().mousePressEvent(e)

    def paintSection(self, p: QPainter, rect, logical: int) -> None:  # noqa: N802
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(rect)
        p.fillRect(r, theme.c("surface"))
        p.setPen(QPen(theme.c("border"), 1))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        if logical == 0:
            box = QRectF(r.x() + 16, r.center().y() - 8, 16, 16)
            LeadDelegate._checkbox(p, box, self.state == 2, False)
            if self.state == 1:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.c("accent"))
                p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4.5, 4.5)
                p.setBrush(theme.c("on_accent"))
                p.drawRoundedRect(QRectF(box.x() + 4, box.center().y() - 1, 8, 2), 1, 1)
        else:
            f = theme.font("small")
            f.setWeight(f.Weight.DemiBold)
            p.setFont(f)
            sorted_here = self.sortIndicatorSection() == logical and COLUMNS[logical].sort
            p.setPen(theme.c("text") if sorted_here else theme.c("text_muted"))
            text = COLUMNS[logical].title
            p.drawText(r.adjusted(12, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, text)
            if sorted_here:
                tw = QFontMetrics(f).horizontalAdvance(text)
                asc = self.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
                p.drawPixmap(int(r.x() + 12 + tw + 5), int(r.center().y() - 6),
                             icons.pixmap("arrow-up" if asc else "arrow-down", "text_muted", 12))
        p.restore()


class LeadsView(QTableView):
    rowActivated = Signal(int)   # lead id

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.hover_row = -1
        self.setHorizontalHeader(LeadsHeader(self))
        self.setMouseTracking(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setSelectionMode(QTableView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setVerticalScrollMode(QTableView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QTableView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(LeadDelegate.ROW_H)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.setItemDelegate(LeadDelegate(self))
        self.setSortingEnabled(True)
        self.setCornerButtonEnabled(False)
        self.horizontalHeader().setStretchLastSection(True)
        self.verticalScrollBar().setSingleStep(22)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        row = self.rowAt(int(e.position().y()))
        if row != self.hover_row:
            old, self.hover_row = self.hover_row, row
            m = self.model()
            if m is not None:
                for rr in (old, row):
                    if rr >= 0:
                        self.viewport().update(self.visualRect(m.index(rr, 0)).united(
                            self.visualRect(m.index(rr, m.columnCount() - 1))).adjusted(-2000, 0, 2000, 0))
        self.setCursor(Qt.CursorShape.PointingHandCursor if row >= 0 else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        self.hover_row = -1
        self.viewport().update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        idx = self.indexAt(e.position().toPoint())
        if idx.isValid() and e.button() == Qt.MouseButton.LeftButton:
            m: LeadsModel = self.model()
            if idx.column() == 0 or e.modifiers() & Qt.KeyboardModifier.ControlModifier:
                m.toggle(idx.row())
            else:
                lid = idx.data(IdRole)
                if lid is not None:
                    self.rowActivated.emit(int(lid))
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        m: LeadsModel = self.model()
        cur = self.currentIndex()
        if e.key() == Qt.Key.Key_Space and cur.isValid():
            m.toggle(cur.row())
            return
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and cur.isValid():
            lid = cur.data(IdRole)
            if lid is not None:
                self.rowActivated.emit(int(lid))
            return
        super().keyPressEvent(e)
