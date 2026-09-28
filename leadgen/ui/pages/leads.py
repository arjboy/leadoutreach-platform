"""Leads page: paged table, filters, saved views, bulk actions, detail drawer, import/export."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QMenu, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from ... import paths
from ...db.repo import PIPELINES, SCORES
from ...services import exporter, importer
from .. import project_actions as pa, registry, theme
from ..project_dialogs import ALL, ProjectPickerDialog
from ..widgets import (
    ConfirmDialog, EmptyState, PromptDialog, Skeleton, apply_shadow, button, label,
)
from ..widgets.base import popup_menu
from ..widgets.plan_widgets import lock_widget, require
from ..widgets.command_palette import Command
from ..widgets.topbar import SearchField
from .base import Page
from .lead_detail import LeadDetail
from .leads_filters import FilterBar
from .leads_model import COL_INDEX, COLUMNS, LeadsModel, LeadsView, fetch_rows

COLUMNS_KEY = "ui.leads.columns"


# ---------------------------------------------------------------------------
# heavy operations - always executed on worker threads
# ---------------------------------------------------------------------------
def _bulk_delete(repo, ids: list[int]) -> int:
    with repo.db.transaction():
        for i in ids:
            repo.delete_lead(int(i))
    return len(ids)


def _bulk_suppress(repo, ids: list[int]) -> int:
    n = 0
    with repo.db.transaction():
        rows = fetch_rows(repo, ids)
        for lead in rows.values():
            if repo.add_suppression(lead.get("phone_norm") or None, lead.get("email") or None, "Marked do not contact"):
                n += 1
            repo.log_activity(lead["id"], "suppressed", "Added to do-not-contact list")
        repo.bulk_set(ids, "status", "optout")
    return n


def _export(repo, path: str, filters: dict[str, Any] | None, ids: list[int] | None,
            project_id: int | None = None) -> int:
    rows = None
    if ids is not None:
        got = fetch_rows(repo, ids)
        rows = [got[i] for i in ids if i in got]
    fn = exporter.export_xlsx if path.lower().endswith(".xlsx") else exporter.export_csv
    return fn(path, rows=rows, repo=repo if rows is None else None, filters=filters if rows is None else None,
              project_id=project_id if rows is None else None)


def _import(repo, path: str, cc: str, project_id: int | None = None) -> dict[str, int]:
    fn = importer.import_xlsx if path.lower().endswith((".xlsx", ".xlsm")) else importer.import_csv
    return fn(path, repo, cc, project_id=project_id)


class BulkBar(QFrame):
    """Floating action bar that appears while leads are selected."""

    def __init__(self, page: "LeadsPage") -> None:
        super().__init__(page.table_host)
        self.page = page
        self.setObjectName("BulkBar")
        apply_shadow(self, "lg")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 8, 8)
        lay.setSpacing(4)
        self.count = label("", None)
        self.count.setStyleSheet("font-weight: 600;")
        lay.addWidget(self.count)
        self.all_btn = button("", variant="link")
        self.all_btn.clicked.connect(page.select_all_matching)
        lay.addWidget(self.all_btn)
        lay.addSpacing(8)

        def menu_btn(text: str, icon: str, items: list[tuple[str, Any]]):
            b = button(text, icon, "ghost", "sm")
            m = QMenu(b)
            for label_text, fn in items:
                m.addAction(label_text, fn)
            popup_menu(b, m)
            return b

        lay.addWidget(menu_btn("Pipeline", "kanban", [(p, lambda _=False, p=p: page.bulk_set("pipeline", p))
                                                      for p in PIPELINES]))
        lay.addWidget(menu_btn("Score", "flame", [(s, lambda _=False, s=s: page.bulk_set("score", s)) for s in SCORES]))
        lay.addWidget(menu_btn("Tags", "tag", [("Add a tag…", page.bulk_add_tag_prompt),
                                               ("Remove a tag…", page.bulk_remove_tag_prompt)]))
        self._labelled = []
        proj = menu_btn("Project", "folder", [("Move to project…", page.bulk_move_dialog),
                                              ("Copy to project…", page.bulk_copy_dialog)])
        proj.setToolTip("Move or copy the selected leads to another project")
        lay.addWidget(proj)
        self._labelled.append((proj, "Project"))
        for text, icon, fn, tip in (
            ("Outreach", "send", page.request_queue, "Add to the outreach queue"),
            ("Do not contact", "ban", page.bulk_suppress, "Add to the do-not-contact list"),
            ("Export", "download", page.export_selection, "Export the selected leads"),
        ):
            b = button(text, icon, "ghost", "sm", tooltip=tip)
            b.clicked.connect(fn)
            lay.addWidget(b)
            self._labelled.append((b, text))
            if text == "Export":
                lock_widget(page.ctx, b, "export")
        d = button("Delete", "trash", "ghost", "sm", icon_role="danger")
        d.setStyleSheet(f"color: {theme.hex_('danger')};")
        theme.on_change(lambda *_: d.setStyleSheet(f"color: {theme.hex_('danger')};"), d)
        d.clicked.connect(page.bulk_delete)
        lay.addWidget(d)
        self._labelled.append((d, "Delete"))
        self._compact = False
        lay.addSpacing(4)
        x = button("", "x", "ghost", "sm", tooltip="Clear selection (Esc)")
        x.clicked.connect(page.model.clear_checked)
        lay.addWidget(x)
        self.hide()

    def update_count(self, n: int, total: int) -> None:
        self.count.setText(f"{n:,} selected")
        self.all_btn.setText(f"Select all {total:,}" if n < total else "")
        self.all_btn.setVisible(n < total)
        self.adjustSize()
        self.reposition()

    def _set_compact(self, on: bool) -> None:
        """Icon-only secondary actions when the table is too narrow for the full bar."""
        if on == self._compact:
            return
        self._compact = on
        for b, text in self._labelled:
            b.setText("" if on else text)
            b.setToolTip(text if on else b.toolTip())
            b.setProperty("icononly", on)
            b.style().unpolish(b)
            b.style().polish(b)

    def reposition(self) -> None:
        host = self.parentWidget()
        self._set_compact(False)
        self.adjustSize()
        if self.width() > host.width() - 24:
            self._set_compact(True)
        self.adjustSize()
        self.move((host.width() - self.width()) // 2, host.height() - self.height() - 24)
        self.raise_()


class LeadsPage(Page):
    key = "leads"
    queueRequested = Signal(list)   # lead ids; connected by the Outreach milestone

    def __init__(self, ctx) -> None:
        super().__init__(ctx, "Leads", "")
        self.body.setSpacing(14)
        self.model = LeadsModel(ctx, self)
        self._text = ""
        self._first_load = True
        self._dirty = False

        imp = button("Import", "upload")
        imp.clicked.connect(self.import_dialog)
        exp = self.export_btn = button("Export", "download", tooltip="Export the leads in this view (Ctrl+E)")
        exp.clicked.connect(self.export_dialog)
        find = button("Find leads", "search", "primary")
        find.clicked.connect(lambda: ctx.navigate("search"))
        for b in (imp, exp, find):
            self.header_actions.addWidget(b)
        lock_widget(ctx, imp, "import")                  # plan feature gates: dimmed + lock icon + tooltip
        lock_widget(ctx, exp, "export")

        # saved views row
        self.views_bar = QWidget()
        self.views_row = QHBoxLayout(self.views_bar)
        self.views_row.setContentsMargins(0, 0, 0, 0)
        self.views_row.setSpacing(6)
        self.body.addWidget(self.views_bar)

        # toolbar: search + filters + columns
        self.toolbar = QWidget()
        tb = QHBoxLayout(self.toolbar)
        tb.setContentsMargins(0, 0, 0, 0)
        tb.setSpacing(8)
        self.search = SearchField("Search leads", "Ctrl F")
        self.search.setMinimumWidth(150)
        self.search.setMaximumWidth(300)
        self.search.textChanged.connect(self._on_text)
        tb.addWidget(self.search)
        self.filters = FilterBar(ctx.repo, project_id=lambda: ctx.active_project_id)
        self.filters.changed.connect(self._apply_filters)
        # pills scroll sideways instead of forcing a wider window when many filters are active
        pill_scroll = QScrollArea()
        pill_scroll.setWidget(self.filters)
        pill_scroll.setWidgetResizable(True)
        pill_scroll.setFrameShape(QFrame.Shape.NoFrame)
        pill_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        pill_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        pill_scroll.setFixedHeight(34)
        pill_scroll.setMinimumWidth(200)
        tb.addWidget(pill_scroll, 1)
        self.columns_btn = button("", "columns", "ghost", tooltip="Show or hide columns")
        self.col_menu = QMenu(self.columns_btn)
        popup_menu(self.columns_btn, self.col_menu)
        tb.addWidget(self.columns_btn)
        self.body.addWidget(self.toolbar)

        # table card
        self.table_host = QFrame()
        self.table_host.setProperty("card", True)
        th = QVBoxLayout(self.table_host)
        th.setContentsMargins(1, 1, 1, 1)
        th.setSpacing(0)
        self.stack = QStackedWidget()
        th.addWidget(self.stack)
        self.view = LeadsView()
        self.view.setModel(self.model)
        self.view.horizontalHeader().setSortIndicator(COL_INDEX["created_at"], Qt.SortOrder.DescendingOrder)
        self.view.rowActivated.connect(self.open_detail)
        self.view.horizontalHeader().selectAllClicked.connect(self._header_toggle)
        self.stack.addWidget(self.view)
        sk = QWidget()
        skl = QVBoxLayout(sk)
        skl.setContentsMargins(20, 18, 20, 18)
        skl.addWidget(Skeleton([0.95, 0.9, 0.93, 0.88, 0.95, 0.9, 0.92, 0.86, 0.94, 0.9], bar_height=14, gap=22))
        skl.addStretch(1)
        self.stack.addWidget(sk)
        self.no_match = EmptyState("No leads match these filters",
                                   "Try removing a filter or searching for something shorter.", kind="search",
                                   action=("Clear filters", self.clear_filters), compact=True)
        self.stack.addWidget(self.no_match)
        self.no_leads = EmptyState(
            "No leads yet",
            "Find businesses on Google Maps or import a spreadsheet you already have. Duplicates are skipped "
            "automatically.", kind="table", action=("Find leads", lambda: ctx.navigate("search")),
            secondary=("Import CSV or Excel", self.import_dialog), action_icon="search")
        self.stack.addWidget(self.no_leads)
        self.body.addWidget(self.table_host, 1)

        foot = QHBoxLayout()
        self.count_label = label("", "small")
        foot.addWidget(self.count_label)
        foot.addStretch(1)
        self.hint_label = label("Click a row to open it. Space or the checkbox selects.", "faint")
        foot.addWidget(self.hint_label)
        self.body.addLayout(foot)

        self.bulk = BulkBar(self)
        self.table_host.installEventFilter(self)
        self.drawer = None

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self._push_filters)
        self._save_cols = QTimer(self)
        self._save_cols.setSingleShot(True)
        self._save_cols.setInterval(400)
        self._save_cols.timeout.connect(self.save_state)

        self.model.loadingChanged.connect(self._on_loading)
        self.model.refreshed.connect(self._on_refreshed)
        self.model.checkedChanged.connect(self._on_checked)
        self.model.modelReset.connect(self._on_checked_reset)
        ctx.leadsChanged.connect(self._on_external_change)
        ctx.activeProjectChanged.connect(self._on_project_changed)
        ctx.projectsChanged.connect(self._sync_project)
        self._restore_columns()
        self.view.horizontalHeader().sectionResized.connect(lambda *_: self._save_cols.start())
        self._build_views()
        self._sync_project()
        self.model.refresh()

    # ---- project scope ---------------------------------------------------------------
    def _sync_project(self) -> None:
        """Header chip, Project column (only in All projects) and empty-state copy follow the active project."""
        pr = self.ctx.active_project()
        self.no_leads.title.setText(f"No leads in {pr['name']} yet" if pr else "No leads yet")
        self.view.setColumnHidden(COL_INDEX["project"], pr is not None)
        self._project_name = pr["name"] if pr else None

    def _on_project_changed(self, _pid) -> None:
        self._sync_project()
        self.model.checked.clear()
        self._build_views()

    # ---- state / columns -------------------------------------------------------
    def _restore_columns(self) -> None:
        st = self.ctx.json_setting(COLUMNS_KEY, {}) or {}
        hidden = set(st.get("hidden", [c.key for c in COLUMNS if not c.default]))
        widths = st.get("widths", {})
        hh = self.view.horizontalHeader()
        for i, c in enumerate(COLUMNS):
            hh.resizeSection(i, int(widths.get(c.key, c.width)))
            self.view.setColumnHidden(i, c.key in hidden and c.key != "sel")
        hh.setSectionResizeMode(0, hh.ResizeMode.Fixed)
        if hasattr(self, "_project_name"):
            self.view.setColumnHidden(COL_INDEX["project"], self._project_name is not None)
        self._build_col_menu()

    def _build_col_menu(self) -> None:
        self.col_menu.clear()
        for i, c in enumerate(COLUMNS):
            if c.key in ("sel", "name", "project"):
                continue
            a = QAction(c.title, self.col_menu)
            a.setCheckable(True)
            a.setChecked(not self.view.isColumnHidden(i))
            a.toggled.connect(lambda on, i=i: (self.view.setColumnHidden(i, not on), self.save_state()))
            self.col_menu.addAction(a)
        self.col_menu.addSeparator()
        self.col_menu.addAction("Reset columns", self._reset_columns)

    def _reset_columns(self) -> None:
        self.ctx.set_json_setting(COLUMNS_KEY, {})
        self._restore_columns()

    def column_state(self) -> dict[str, Any]:
        hh = self.view.horizontalHeader()
        return {
            "hidden": [c.key for i, c in enumerate(COLUMNS) if self.view.isColumnHidden(i)],
            "widths": {c.key: hh.sectionSize(i) for i, c in enumerate(COLUMNS) if not self.view.isColumnHidden(i)},
        }

    def save_state(self) -> None:
        self.ctx.set_json_setting(COLUMNS_KEY, self.column_state())

    # ---- saved views ---------------------------------------------------------------
    def _build_views(self) -> None:
        while self.views_row.count():
            it = self.views_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.views_row.addWidget(label("Views", "caption"))
        allb = button("All leads", size="sm")
        allb.setProperty("pill", True)
        allb.setCheckable(True)
        allb.setChecked(not self.current_filters())
        allb.clicked.connect(self.clear_filters)
        self.views_row.addWidget(allb)
        cur = self.current_filters()
        for v in self.ctx.repo.list_saved_views():
            b = button(v["name"], "bookmark", size="sm", icon_role="text_muted")
            b.setProperty("pill", True)
            b.setCheckable(True)
            b.setChecked(bool(cur) and v["filters"] == cur)
            b.clicked.connect(lambda _=False, f=v["filters"]: self.apply_view(f))
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _p, v=v, b=b: self._view_menu(v, b))
            b.setToolTip("Right-click to rename or delete")
            self.views_row.addWidget(b)
        self.save_view_btn = button("Save view", "plus", "ghost", "sm")
        self.save_view_btn.clicked.connect(self.save_view_prompt)
        self.save_view_btn.setEnabled(bool(cur))
        self.views_row.addWidget(self.save_view_btn)
        self.views_row.addStretch(1)

    def _view_menu(self, v: dict[str, Any], b) -> None:
        m = QMenu(self)
        m.addAction("Rename…", lambda: self._rename_view(v))
        m.addAction("Update with current filters",
                    lambda: (self.ctx.repo.update_saved_view(v["id"], filters=self.current_filters()),
                             self._build_views(), self.ctx.toast(f"Updated view {v['name']}", "success")))
        m.addSeparator()
        m.addAction("Delete view", lambda: (self.ctx.repo.delete_saved_view(v["id"]), self._build_views(),
                                            self.ctx.toast(f"Deleted view {v['name']}")))
        m.exec(b.mapToGlobal(b.rect().bottomLeft()))

    def _rename_view(self, v: dict[str, Any]) -> None:
        name = PromptDialog.ask(self, "Rename view", value=v["name"], confirm_text="Rename")
        if name:
            self.ctx.repo.update_saved_view(v["id"], name=name)
            self._build_views()

    def save_view_prompt(self) -> None:
        name = PromptDialog.ask(self, "Save this view", "Saved views appear above the table so you can come back "
                                "to the same filters in one click.", "e.g. Pune dentists without a website",
                                "Save view", icon="bookmark")
        if name:
            self.save_view(name)

    def save_view(self, name: str) -> int:
        vid = self.ctx.repo.add_saved_view(name, self.current_filters())
        self._build_views()
        self.ctx.toast(f"Saved view {name}", "success")
        return vid

    def apply_view(self, filters: dict[str, Any]) -> None:
        f = dict(filters)
        text = f.pop("text", "")
        self.search.blockSignals(True)
        self.search.setText(text or "")
        self.search.blockSignals(False)
        self._text = text or ""
        self.filters.set_filters(f)

    # ---- filtering ----------------------------------------------------------------------
    def current_filters(self) -> dict[str, Any]:
        f = self.filters.filters()
        if self._text:
            f["text"] = self._text
        return f

    def _on_text(self, text: str) -> None:
        self._text = text.strip()
        self._debounce.start()

    def _apply_filters(self, _f: dict[str, Any]) -> None:
        self._debounce.start(0)

    def _push_filters(self) -> None:
        self.model.set_filters(self.current_filters())
        self._build_views()

    def clear_filters(self) -> None:
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._text = ""
        self.filters.clear()

    # ---- model feedback -----------------------------------------------------------------
    def _on_loading(self, on: bool) -> None:
        if on and self._first_load:
            self.stack.setCurrentIndex(1)

    def _on_refreshed(self, n: int) -> None:
        self._first_load = False
        if n == 0:
            self.stack.setCurrentWidget(self.no_match if self.current_filters() else self.no_leads)
        else:
            self.stack.setCurrentWidget(self.view)
        filtered = bool(self.current_filters())
        workspace_empty = n == 0 and not filtered
        for w in (self.views_bar, self.toolbar, self.count_label, self.hint_label):
            w.setVisible(not workspace_empty)
        self.count_label.setText(f"{n:,} lead{'s' if n != 1 else ''}" + (" match these filters" if filtered else ""))
        where = getattr(self, "_project_name", None) or "all projects"
        self.subtitle_label.setText(f"{n:,} matching" if filtered else f"{n:,} in {where}")
        self.subtitle_label.setVisible(not workspace_empty)
        self._on_checked(len(self.model.checked))

    def _on_checked_reset(self) -> None:
        self._header_state()

    def _on_checked(self, n: int) -> None:
        self._header_state()
        if n:
            self.bulk.update_count(n, len(self.model.ids))
            self.bulk.show()
            self.bulk.reposition()
        else:
            self.bulk.hide()

    def _header_state(self) -> None:
        n, total = len(self.model.checked), len(self.model.ids)
        self.view.horizontalHeader().set_state(0 if n == 0 else 2 if n >= total and total else 1)

    def _header_toggle(self) -> None:
        if self.model.checked:
            self.model.clear_checked()
        else:
            self.select_all_matching()

    def select_all_matching(self) -> None:
        self.model.check_all()

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.table_host and ev.type() == QEvent.Type.Resize and self.bulk.isVisible():
            self.bulk.reposition()
        return False

    def _on_external_change(self) -> None:
        if self.isVisible():
            self.model.refresh()
        else:
            self._dirty = True

    def on_show(self) -> None:
        if self._dirty:
            self._dirty = False
            self.model.refresh()

    def on_navigate(self, payload: dict[str, Any]) -> None:
        if "filters" in payload or "text" in payload:
            f = dict(payload.get("filters") or {})
            if payload.get("text") is not None:
                f["text"] = payload["text"]
            self.apply_view(f)
        action = payload.get("action")
        if action == "import":
            QTimer.singleShot(0, self.import_dialog)
        elif action == "export":
            QTimer.singleShot(0, self.export_dialog)
        elif action == "open" and payload.get("id"):
            self.open_detail(int(payload["id"]))

    def focus_search(self) -> bool:
        self.search.setFocus()
        self.search.selectAll()
        return True

    def export(self) -> bool:
        if self.model.checked:
            self.export_selection()
        else:
            self.export_dialog()
        return True

    def commands(self) -> list[Command]:
        return [
            Command("Save current filters as a view", "Leads", "bookmark", self.save_view_prompt),
            Command("Clear all filters", "Leads", "x", self.clear_filters),
            Command("Select all matching leads", "Leads", "check", self.select_all_matching),
        ]

    # ---- detail drawer ----------------------------------------------------------------------
    def _drawer(self):
        win = self.ctx.window
        return win.drawer if win is not None else None

    def open_detail(self, lead_id: int) -> LeadDetail | None:
        lead = self.ctx.repo.get_lead(lead_id)
        if lead is None:
            return None
        d = LeadDetail(self.ctx, dict(lead))
        d.changed.connect(self._detail_changed)
        d.deleteRequested.connect(lambda i: self.delete_ids([i]))
        d.suppressRequested.connect(lambda i: self.suppress_ids([i]))
        d.exportRequested.connect(self.export_lead_data)
        drawer = self._drawer()
        if drawer is not None:
            drawer.open(d, "Lead")
        return d

    def _detail_changed(self, lead_id: int, fields: dict[str, Any]) -> None:
        self.model.patch(lead_id, fields)
        if set(fields) & {"pipeline", "score", "status"}:
            self.ctx.leadsChanged.emit()

    # ---- bulk actions ------------------------------------------------------------------------
    def _selected(self) -> list[int]:
        return self.model.checked_ids()

    def _after_bulk(self, msg: str, clear: bool = True) -> None:
        if clear:
            self.model.checked.clear()
        self.model.refresh()
        self.ctx.leadsChanged.emit()
        self.ctx.toast(msg, "success")

    def bulk_set(self, field: str, value: str) -> None:
        ids = self._selected()
        if not ids:
            return
        self.ctx.run(self.ctx.repo.bulk_set, ids, field, value,
                     on_result=lambda n: self._after_bulk(f"{field.capitalize()} set to {value} for {n:,} leads",
                                                          clear=False))

    def bulk_add_tag_prompt(self) -> None:
        tag = PromptDialog.ask(self, "Add a tag", f"The tag is added to {len(self.model.checked):,} selected leads.",
                               "e.g. follow-up", "Add tag", icon="tag")
        if tag:
            self.bulk_tag(tag, add=True)

    def bulk_remove_tag_prompt(self) -> None:
        tag = PromptDialog.ask(self, "Remove a tag", "Leads without this tag are left unchanged.", "Tag name",
                               "Remove tag", icon="tag")
        if tag:
            self.bulk_tag(tag, add=False)

    def bulk_tag(self, tag: str, add: bool = True) -> None:
        ids = self._selected()
        if not ids:
            return
        fn = self.ctx.repo.add_tags if add else self.ctx.repo.remove_tags
        verb = "Added" if add else "Removed"
        self.ctx.run(fn, ids, tag, on_result=lambda _r: self._after_bulk(
            f"{verb} tag {tag} {'to' if add else 'from'} {len(ids):,} leads", clear=False))

    def bulk_suppress(self) -> None:
        self.suppress_ids(self._selected())

    def suppress_ids(self, ids: list[int], confirm: bool = True) -> None:
        if not ids:
            return
        if confirm and not ConfirmDialog.ask(
                self, f"Stop contacting {len(ids):,} lead{'s' if len(ids) != 1 else ''}?",
                "Their phone numbers and emails go on the do-not-contact list, and outreach will always skip them. "
                "You can undo this in Settings.", "Add to list", icon="ban"):
            return
        self.ctx.run(_bulk_suppress, self.ctx.repo, ids,
                     on_result=lambda n: self._after_bulk(f"Added {len(ids):,} leads to the do-not-contact list"))

    def bulk_delete(self) -> None:
        self.delete_ids(self._selected())

    def delete_ids(self, ids: list[int], confirm: bool = True) -> None:
        if not ids:
            return
        if confirm and not ConfirmDialog.ask(
                self, f"Delete {len(ids):,} lead{'s' if len(ids) != 1 else ''}?",
                "This removes the leads and their activity history for good. It can't be undone.",
                "Delete", danger=True):
            return
        drawer = self._drawer()
        if drawer is not None and drawer.is_open():
            drawer.close_drawer()
        self.ctx.run(_bulk_delete, self.ctx.repo, ids,
                     on_result=lambda n: self._after_bulk(f"Deleted {n:,} lead{'s' if n != 1 else ''}"))

    # ---- move / copy to another project ----------------------------------------------------
    def bulk_move_dialog(self) -> None:
        self._transfer_dialog(copy=False)

    def bulk_copy_dialog(self) -> None:
        self._transfer_dialog(copy=True)

    def _transfer_dialog(self, copy: bool, ids: list[int] | None = None) -> None:
        ids = ids or self._selected()
        if not ids:
            return
        cur = self.ctx.active_project_id
        n = len(ids)
        verb = "Copy" if copy else "Move"
        body = (f"{n:,} lead{'s' if n != 1 else ''} will be copied. Copies start as New in the other project."
                if copy else f"{n:,} lead{'s' if n != 1 else ''} will move. Leads that already exist in the "
                "destination are merged into the existing ones.")
        ok, pid = ProjectPickerDialog.ask(self, self.ctx, f"{verb} to project", body, verb,
                                          exclude=[cur] if cur is not None else [],
                                          icon="copy" if copy else "folder")
        if ok and pid not in (None, ALL):
            self.transfer(ids, int(pid), copy)

    def transfer(self, ids: list[int], project_id: int, copy: bool = False) -> None:
        target = self.ctx.repo.get_project(project_id)
        if target is None or not ids:
            return
        fn = self.ctx.repo.copy_leads if copy else self.ctx.repo.move_leads
        name = target["name"]

        def done(res: dict[str, int]) -> None:
            msg = pa.describe_copy(res, name) if copy else pa.describe_move(res, name)
            self._after_bulk(msg)
            self.ctx.projects_changed()
        self.ctx.run(fn, list(ids), int(project_id), on_result=done,
                     on_error=lambda m: self.ctx.toast(f"Could not {'copy' if copy else 'move'} leads: {m}",
                                                       "danger", timeout=8000))

    def request_queue(self) -> None:
        ids = self._selected()
        if not ids:
            return
        self.queueRequested.emit(ids)
        spec = registry.page("outreach")
        if spec is None or not spec.available:
            self.ctx.toast(f"Outreach arrives in a later update. Your {len(ids):,} selected leads stay selected.",
                           "info")

    # ---- import / export ----------------------------------------------------------------------
    def import_dialog(self) -> None:
        if not require(self.ctx, "import"):
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import leads", str(Path.home()),
                                              "Spreadsheets (*.csv *.xlsx);;CSV (*.csv);;Excel (*.xlsx)")
        if not path:
            return
        ok, pid = ProjectPickerDialog.ask(
            self, self.ctx, "Import into which project?",
            f"Leads from {Path(path).name} are added to the project you choose. Duplicates within it are skipped.",
            "Import", preselect=self.ctx.active_project_id, icon="upload")
        if ok and pid not in (None, ALL):
            self.import_file(path, project_id=int(pid))

    def import_file(self, path: str, project_id: int | None = None) -> None:
        if not require(self.ctx, "import"):
            return
        pid = project_id if project_id is not None else self.ctx.active_project_id
        target = self.ctx.repo.get_project(pid) if pid is not None else None
        self.ctx.toast(f"Importing {Path(path).name}…", "info", timeout=2000)

        def done(c: dict[str, int]) -> None:
            self.model.refresh()
            self.ctx.leadsChanged.emit()
            self.ctx.projects_changed()
            extra = []
            if c.get("duplicate"):
                extra.append(f"{c['duplicate']:,} duplicates skipped")
            if c.get("invalid"):
                extra.append(f"{c['invalid']:,} rows without a name or valid phone")
            into = f" into {target['name']}" if target else ""
            switch = None
            if target is not None and target["id"] != self.ctx.active_project_id and c.get("added"):
                switch = ("Open project", lambda: pa.open_project(self.ctx, int(target["id"])))
            self.ctx.toast(f"Imported {c.get('added', 0):,} leads{into}" + (f". {', '.join(extra)}." if extra else "."),
                           "success", action=switch, timeout=6000)
        self.ctx.run(_import, self.ctx.repo, path, self.ctx.country_code, pid, on_result=done,
                     on_error=lambda m: self.ctx.toast(f"Import failed: {m}", "danger", timeout=8000))

    def _default_export_path(self, suffix: str = "") -> str:
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        proj = getattr(self, "_project_name", None)
        slug = "".join(ch if ch.isalnum() else "-" for ch in proj).strip("-").lower()[:30] if proj else ""
        return str(paths.exports_dir() / f"leads{'-' + slug if slug else ''}{suffix}-{stamp}.csv")

    def export_dialog(self) -> None:
        if not require(self.ctx, "export"):
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export leads", self._default_export_path(),
                                              "CSV (*.csv);;Excel (*.xlsx)")
        if path:
            self.export_to(path, self.current_filters(), None)

    def export_selection(self) -> None:
        if not require(self.ctx, "export"):
            return
        ids = self._selected()
        if not ids:
            return self.export_dialog()
        path, _ = QFileDialog.getSaveFileName(self, "Export selected leads", self._default_export_path("-selected"),
                                              "CSV (*.csv);;Excel (*.xlsx)")
        if path:
            self.export_to(path, None, ids)

    def export_to(self, path: str, filters: dict[str, Any] | None, ids: list[int] | None) -> None:
        if not require(self.ctx, "export"):
            return
        def done(n: int) -> None:
            folder = str(Path(path).parent)
            self.ctx.toast(f"Exported {n:,} leads to {Path(path).name}", "success",
                           action=("Show file", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(folder))),
                           timeout=7000)
        self.ctx.run(_export, self.ctx.repo, path, filters, ids, self.ctx.active_project_id, on_result=done,
                     on_error=lambda m: self.ctx.toast(f"Export failed: {m}", "danger", timeout=8000))

    def export_lead_data(self, lead_id: int) -> None:
        lead = self.ctx.repo.get_lead(lead_id)
        if lead is None:
            return
        safe = "".join(ch for ch in (lead["name"] or "lead") if ch.isalnum() or ch in " -_").strip()[:40] or "lead"
        path, _ = QFileDialog.getSaveFileName(self, "Export this lead's data",
                                              str(paths.exports_dir() / f"{safe}-data.json"), "JSON (*.json)")
        if path:
            exporter.export_lead_data(self.ctx.repo, lead_id, path)
            self.ctx.toast("Lead data exported", "success",
                           action=("Show file", lambda: QDesktopServices.openUrl(
                               QUrl.fromLocalFile(str(Path(path).parent)))))


def create(ctx) -> LeadsPage:
    return LeadsPage(ctx)
