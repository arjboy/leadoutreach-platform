"""Projects page: one card per client / niche. Clicking a card makes it the active project."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import fmt, icons, project_actions as pa, theme
from ..widgets import Badge, Card, EmptyState, Skeleton, button, divider, label
from ..widgets.base import ElidedLabel
from ..widgets.project import _qcolor
from .base import Page

MIN_CARD_W = 300
MAX_COLS = 4


def load_projects(repo) -> list[dict[str, Any]]:
    """Runs on a worker thread."""
    return [dict(r) for r in repo.list_projects(include_archived=True)]


class _Stat(QWidget):
    def __init__(self, title: str) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.value = label("0", "h2")
        self.value.setFont(theme.tabular(theme.font("h2")))
        lay.addWidget(self.value)
        lay.addWidget(label(title, "caption"))

    def set(self, n: int) -> None:
        self.value.setText(f"{n:,}")


class ProjectCard(QFrame):
    def __init__(self, page: "ProjectsPage", pr: dict[str, Any], active: bool) -> None:
        super().__init__()
        self.page, self.pr, self.active = page, pr, active
        self.archived = pr["status"] == "archived"
        self._hover = False
        self.setProperty("card", True)
        self.setObjectName("ProjectCard")
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(206)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        color = pr["color"]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 20, 14, 16)
        lay.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        tile = QLabel()
        tile.setFixedSize(34, 34)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)

        def paint(*_):
            tile.setPixmap(icons.pixmap("folder", color, 17))
            soft = QColor(color)
            soft.setAlphaF(0.17)
            tile.setStyleSheet(f"background: rgba({soft.red()},{soft.green()},{soft.blue()},{soft.alphaF():.2f});"
                               f"border-radius: 9px; border: none;")
        paint()
        theme.on_change(paint, tile)
        head.addWidget(tile)
        col = QVBoxLayout()
        col.setSpacing(1)
        name = ElidedLabel(pr["name"], "h3")
        name.setStyleSheet("background: transparent; border: none;")
        col.addWidget(name)
        client = ElidedLabel(pr["client"] or "No client set", "small" if pr["client"] else "faint")
        client.setStyleSheet("background: transparent; border: none;")
        col.addWidget(client)
        head.addLayout(col, 1)
        if self.archived:
            head.addWidget(Badge("Archived", role="neutral", dot=False))
        elif active:
            head.addWidget(Badge("Active", role="accent"))
        self.menu_btn = button("", "more", "ghost", "sm", tooltip="Project actions")
        self.menu_btn.clicked.connect(lambda: self.show_menu(self.menu_btn.mapToGlobal(
            QPoint(0, self.menu_btn.height() + 4))))
        head.addWidget(self.menu_btn)
        lay.addLayout(head)

        desc = (pr["description"] or "").strip()
        d = label(self._snippet(desc) if desc else "No description yet.", "muted" if desc else "faint", wrap=True)
        d.setStyleSheet("background: transparent; border: none; font-size: 12px;")
        d.setMinimumHeight(QFontMetrics(d.font()).lineSpacing() * 2 + 4)
        d.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(d)
        lay.addStretch(1)
        div = divider()
        lay.addWidget(div)
        stats = QHBoxLayout()
        stats.setSpacing(8)
        self.stats: dict[str, _Stat] = {}
        for key, title in (("lead_count", "Leads"), ("new_7d", "New this week"), ("high_count", "High priority")):
            s = _Stat(title)
            s.set(int(pr.get(key) or 0))
            s.setStyleSheet("background: transparent;")
            self.stats[key] = s
            stats.addWidget(s, 1)
        lay.addLayout(stats)
        foot = label(f"Last activity {fmt.ago(pr.get('last_activity')) or 'never'}", "faint")
        foot.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(foot)

    @staticmethod
    def _snippet(text: str, limit: int = 110) -> str:
        text = " ".join(text.split())
        return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"

    # ---- interaction -----------------------------------------------------------
    def enterEvent(self, _e) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.open()
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e) -> None:  # noqa: N802
        self.show_menu(e.globalPos())

    def open(self) -> None:
        if self.archived:
            self.show_menu(self.mapToGlobal(QPoint(self.width() // 2, self.height() // 2)))
        else:
            self.page.open_project(int(self.pr["id"]))

    def show_menu(self, pos) -> None:
        m = QMenu(self)
        pid = int(self.pr["id"])
        if not self.archived:
            m.addAction(icons.icon("arrow-up-right", "text_muted", 14), "Open", lambda: self.page.open_project(pid))
            m.addAction(icons.icon("edit", "text_muted", 14), "Edit…", lambda: self.page.edit_project(pid))
            m.addAction(icons.icon("archive", "text_muted", 14), "Archive", lambda: self.page.archive(pid, True))
        else:
            m.addAction(icons.icon("rotate-ccw", "text_muted", 14), "Unarchive", lambda: self.page.archive(pid, False))
            m.addAction(icons.icon("edit", "text_muted", 14), "Edit…", lambda: self.page.edit_project(pid))
        m.addSeparator()
        m.addAction(icons.icon("trash", "danger", 14), "Delete…", lambda: self.page.delete(pid))
        m.exec(pos)

    def paintEvent(self, e) -> None:  # noqa: N802
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = theme.RADIUS["md"]
        # colour bar along the top edge, clipped to the card's rounded corners
        clip = QPainterPath()
        clip.addRoundedRect(r, radius, radius)
        p.save()
        p.setClipPath(clip)
        bar = _qcolor(self.pr["color"])
        if self.archived:
            bar.setAlphaF(0.45)
        p.fillRect(QRectF(r.x(), r.y(), r.width(), 4), bar)
        p.restore()
        if self.active or self._hover:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(theme.c("accent") if self.active else theme.c("border_strong"), 1.5 if self.active else 1))
            p.drawRoundedRect(r, radius, radius)
        p.end()


class ProjectsPage(Page):
    key = "projects"

    def __init__(self, ctx) -> None:
        super().__init__(ctx, "Projects", "Keep the leads for each client or niche in their own space, then switch "
                         "between them from the top bar.", scroll=True)
        self.projects: list[dict[str, Any]] = []
        self.show_archived = False
        self._dirty = True
        self._loading = False
        self._cols = 0
        self.cards: list[ProjectCard] = []
        self.archived_btn = button("Archived", "archive", size="sm")
        self.archived_btn.setProperty("pill", True)
        self.archived_btn.setCheckable(True)
        self.archived_btn.setToolTip("Show archived projects")
        self.archived_btn.toggled.connect(self.set_show_archived)
        self.new_btn = button("New project", "plus", "primary")
        self.new_btn.clicked.connect(self.new_project)
        self.header_actions.addWidget(self.archived_btn)
        self.header_actions.addWidget(self.new_btn)

        self.views = QStackedWidget()
        self.body.addWidget(self.views, 1)
        loading = QWidget()
        lg = QGridLayout(loading)
        lg.setContentsMargins(0, 0, 0, 0)
        lg.setSpacing(16)
        for i in range(3):
            c = Card(padding=20)
            c.add(Skeleton([0.5, 0.8, 0.6, 1, 0.4], bar_height=14, gap=16))
            lg.addWidget(c, 0, i)
        lg.setRowStretch(1, 1)
        self.views.addWidget(loading)
        self.grid_host = QWidget()
        gl = QVBoxLayout(self.grid_host)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(16)
        self.active_grid = QGridLayout()
        self.active_grid.setSpacing(16)
        gl.addLayout(self.active_grid)
        self.only_archived = label("No active projects. Create one or unarchive an existing project.", "muted")
        gl.addWidget(self.only_archived)
        self.arch_head = label("Archived", "section")
        gl.addWidget(self.arch_head)
        self.archived_grid = QGridLayout()
        self.archived_grid.setSpacing(16)
        gl.addLayout(self.archived_grid)
        gl.addStretch(1)
        self.views.addWidget(self.grid_host)
        self.empty = EmptyState(
            "Create your first project",
            "A project keeps the leads for one client or niche together, so restaurants for one client never mix "
            "with dentists for another. Everything in LeadOutreach follows the project you pick.",
            kind="projects", action=("New project", self.new_project), action_icon="plus")
        self.views.addWidget(self.empty)

        ctx.projectsChanged.connect(self._mark_dirty)
        ctx.leadsChanged.connect(self._mark_dirty)
        ctx.activeProjectChanged.connect(lambda *_: self._mark_dirty())

    # ---- data ----------------------------------------------------------------
    def _mark_dirty(self, *_a) -> None:
        self._dirty = True
        if self.isVisible():
            self.refresh()

    def on_show(self) -> None:
        if self._dirty:
            self.refresh()

    def refresh(self, sync: bool = False) -> None:
        if self._loading and not sync:
            return
        self._dirty = False
        if sync:
            self._apply(load_projects(self.ctx.repo))
            return
        self._loading = True
        if not self.projects:
            self.views.setCurrentIndex(0)
        self.ctx.run(load_projects, self.ctx.repo, on_result=self._loaded, on_error=self._failed)

    def _failed(self, msg: str) -> None:
        self._loading = False
        self.ctx.toast(f"Could not load projects: {msg}", "danger")

    def _loaded(self, rows: list[dict[str, Any]]) -> None:
        self._loading = False
        self._apply(rows)
        if self._dirty:   # changed again while loading
            self.refresh()

    def _apply(self, rows: list[dict[str, Any]]) -> None:
        self.projects = rows
        active = [r for r in rows if r["status"] == "active"]
        archived = [r for r in rows if r["status"] == "archived"]
        self.archived_btn.setVisible(bool(archived))
        if not archived and self.show_archived:
            self.archived_btn.setChecked(False)
        self.subtitle_label.setText("Keep the leads for each client or niche in their own space, then switch "
                                    "between them from the top bar." if rows else "")
        self.subtitle_label.setVisible(bool(rows))
        self.new_btn.setVisible(bool(rows))
        if not rows:
            self.views.setCurrentWidget(self.empty)
            return
        self._active_id = self.ctx.active_project_id
        self.views.setCurrentWidget(self.grid_host)
        self._clear(self.active_grid)
        self._clear(self.archived_grid)
        self.cards = []
        for pr in active:
            self.cards.append(ProjectCard(self, pr, pr["id"] == self._active_id))
        show_arch = self.show_archived and bool(archived)
        for pr in archived if show_arch else []:
            self.cards.append(ProjectCard(self, pr, False))
        self.only_archived.setVisible(not active)
        self.arch_head.setVisible(show_arch)
        self._place(active_n=len(active))

    def _clear(self, grid: QGridLayout) -> None:
        while grid.count():
            it = grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def _columns(self) -> int:
        w = max(self.grid_host.width(), self.width() - 64)
        return max(1, min(MAX_COLS, (w + 16) // (MIN_CARD_W + 16)))

    def _place(self, active_n: int | None = None) -> None:
        if active_n is None:
            active_n = sum(1 for c in self.cards if not c.archived)
        cols = self._cols = self._columns()
        for g in (self.active_grid, self.archived_grid):
            for i in range(cols):
                g.setColumnStretch(i, 1)
            for i in range(cols, MAX_COLS + 1):
                g.setColumnStretch(i, 0)
        a = b = 0
        for c in self.cards:
            grid, n = (self.archived_grid, b) if c.archived else (self.active_grid, a)
            grid.addWidget(c, n // cols, n % cols)
            if c.archived:
                b += 1
            else:
                a += 1

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        if self.cards and self._columns() != self._cols:
            # re-seat the cards in the new column count
            for g in (self.active_grid, self.archived_grid):
                while g.count():
                    g.takeAt(0)
            self._place()

    # ---- actions ------------------------------------------------------------------
    def set_show_archived(self, on: bool) -> None:
        self.show_archived = on
        self._apply(self.projects) if self.projects else None

    def new_project(self) -> None:
        pid = pa.new_project(self.ctx, self.window(), activate=True)
        if pid is not None:
            self.refresh()

    def open_project(self, pid: int) -> None:
        pa.open_project(self.ctx, pid)

    def edit_project(self, pid: int) -> None:
        pa.edit_project(self.ctx, self.window(), pid)

    def archive(self, pid: int, archived: bool) -> None:
        pa.set_archived(self.ctx, pid, archived)

    def delete(self, pid: int, choice=None) -> None:
        pa.delete_project(self.ctx, self.window(), pid, choice)

    def card_for(self, name: str) -> ProjectCard | None:
        return next((c for c in self.cards if c.pr["name"] == name), None)

    def commands(self) -> list:
        from ..widgets.command_palette import Command

        return [Command("Show archived projects", "Projects", "archive",
                        lambda: self.archived_btn.setChecked(True), "", "archive")]


def create(ctx) -> ProjectsPage:
    return ProjectsPage(ctx)
