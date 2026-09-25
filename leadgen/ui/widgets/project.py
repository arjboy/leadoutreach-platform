"""Project building blocks: colour chip, colour palette, top-bar switcher and the inline project selector."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QWidget

from ...db.migrations import PROJECT_PALETTE
from .. import icons, theme
from .base import plain_tip, repolish

ALL_PROJECTS = "All projects"


def _qcolor(hex_color: str | None, alpha: float | None = None) -> QColor:
    col = QColor(hex_color or "#8A93A6")
    if not col.isValid():
        col = QColor("#8A93A6")
    if alpha is not None:
        col.setAlphaF(alpha)
    return col


def dot_icon(hex_color: str | None, size: int = 12) -> QIcon:
    """Small filled circle used in menus and lists."""
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_qcolor(hex_color))
    m = size * dpr * 0.14
    p.drawEllipse(QRectF(m, m, size * dpr - 2 * m, size * dpr - 2 * m))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return QIcon(pm)


def _chip_font():
    return theme.font("caption")


def chip_width(text: str, max_width: int | None = None) -> int:
    w = QFontMetrics(_chip_font()).horizontalAdvance(text) + 28
    return min(w, max_width) if max_width else w


def paint_project_chip(p: QPainter, x: float, cy: float, text: str, color: str | None, max_width: float | None = None,
                       height: int = 20) -> float:
    """Soft chip tinted with the project colour: dot + name. Returns the painted width."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    f = _chip_font()
    p.setFont(f)
    fm = QFontMetrics(f)
    w = chip_width(text, int(max_width) if max_width else None)
    r = QRectF(x, cy - height / 2, w, height)
    path = QPainterPath()
    path.addRoundedRect(r, height / 2, height / 2)
    if color:
        p.fillPath(path, _qcolor(color, 0.17 if theme.current_name() == "dark" else 0.15))
        dot = _qcolor(color)
    else:
        p.fillPath(path, theme.c("neutral_soft"))
        dot = theme.c("text_faint")
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(dot)
    p.drawEllipse(QRectF(r.x() + 8, cy - 3, 6, 6))
    p.setPen(theme.c("text"))
    p.drawText(QRectF(r.x() + 18, r.y(), w - 24, height), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
               fm.elidedText(text, Qt.TextElideMode.ElideRight, int(w - 24)))
    p.restore()
    return w


class ProjectChip(QWidget):
    """Read-only chip: ``ProjectChip("Restaurants", "#6366F1")``. ``color=None`` draws a neutral chip."""

    def __init__(self, text: str = "", color: str | None = None, max_width: int | None = 200, parent=None) -> None:
        super().__init__(parent)
        self._text, self._color, self._max = text, color, max_width
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        theme.on_change(lambda *_: self.update(), self)

    def set(self, text: str, color: str | None) -> None:
        self._text, self._color = text, color
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._text

    def color(self) -> str | None:
        return self._color

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(chip_width(self._text, self._max), 22)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        paint_project_chip(p, 0, self.height() / 2, self._text, self._color, self._max)
        p.end()


class ColorPalette(QWidget):
    """Row of round swatches; exactly one is selected."""
    changed = Signal(str)

    def __init__(self, colors=PROJECT_PALETTE, value: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self._colors = list(colors)
        self._value = value or self._colors[0]
        self._hover = -1
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(30)
        self.setMinimumWidth(len(self._colors) * 28)
        theme.on_change(lambda *_: self.update(), self)

    def value(self) -> str:
        return self._value

    def set_value(self, v: str) -> None:
        if v and v.upper() != self._value.upper():
            self._value = v
            self.update()

    def _rect(self, i: int) -> QRectF:
        return QRectF(i * 28 + 1, 2, 26, 26)

    def _index_at(self, pos) -> int:
        for i in range(len(self._colors)):
            if self._rect(i).contains(pos):
                return i
        return -1

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(len(self._colors) * 28, 30)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        i = self._index_at(e.position())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = -1
        self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        i = self._index_at(e.position())
        if i >= 0 and e.button() == Qt.MouseButton.LeftButton:
            self._value = self._colors[i]
            self.update()
            self.changed.emit(self._value)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i, col in enumerate(self._colors):
            r = self._rect(i)
            on = col.upper() == self._value.upper()
            inner = r.adjusted(4, 4, -4, -4) if (on or i == self._hover) else r.adjusted(3, 3, -3, -3)
            if on:
                p.setPen(QPen(theme.c("text"), 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(r.adjusted(1, 1, -1, -1))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_qcolor(col))
            p.drawEllipse(inner if on else r.adjusted(3, 3, -3, -3))
            if on:
                p.drawPixmap(int(r.center().x() - 6), int(r.center().y() - 6), icons.pixmap("check", "#FFFFFF", 12, 3))
        p.end()


class _Dot(QWidget):
    def __init__(self, color: str | None = None, size: int = 10) -> None:
        super().__init__()
        self._color = color
        self.setFixedSize(size, size)
        theme.on_change(lambda *_: self.update(), self)

    def set_color(self, color: str | None) -> None:
        self._color = color
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        if self._color:
            p.setBrush(_qcolor(self._color))
            p.drawEllipse(self.rect())
        else:
            p.setPen(theme.c("text_faint"))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        p.end()


def _projects_menu(menu: QMenu, projects, current: int | None, on_pick: Callable[[int | None], None],
                   all_option: bool, on_new: Callable[[], None] | None, on_manage: Callable[[], None] | None) -> None:
    menu.clear()
    for pr in projects:
        a = menu.addAction(dot_icon(pr["color"]), pr["name"])
        if pr["id"] == current:
            f = a.font()
            f.setBold(True)
            a.setFont(f)
        a.triggered.connect(lambda _=False, pid=pr["id"]: on_pick(pid))
    if not projects:
        a = menu.addAction("No projects yet")
        a.setEnabled(False)
    if all_option:
        menu.addSeparator()
        a = menu.addAction(icons.icon("layers", "text_muted", 14), ALL_PROJECTS)
        if current is None:
            f = a.font()
            f.setBold(True)
            a.setFont(f)
        a.triggered.connect(lambda _=False: on_pick(None))
    if on_new or on_manage:
        menu.addSeparator()
    if on_new:
        menu.addAction(icons.icon("plus", "text_muted", 14), "New project").triggered.connect(lambda _=False: on_new())
    if on_manage:
        menu.addAction(icons.icon("folder", "text_muted", 14), "Manage projects").triggered.connect(
            lambda _=False: on_manage())


class ProjectSwitcher(QPushButton):
    """Top-bar pill: colour dot + active project name. Opens a dropdown of active projects."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.ctx = None
        self.setProperty("pill", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Switch project")
        self.setMinimumHeight(32)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 8, 0)
        lay.setSpacing(8)
        self.dot = _Dot(None, 10)
        lay.addWidget(self.dot)
        self.name = QLabel(ALL_PROJECTS)
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setStyleSheet("font-weight: 600; background: transparent;")
        lay.addWidget(self.name)
        self.chev = QLabel()
        self.chev.setPixmap(icons.pixmap("chevron-down", "text_faint", 14))
        theme.on_change(lambda *_: self.chev.setPixmap(icons.pixmap("chevron-down", "text_faint", 14)), self.chev)
        lay.addWidget(self.chev)
        self.menu = QMenu(self)
        self.menu.aboutToShow.connect(self._fill)
        self.clicked.connect(self.open_menu)
        self._name_text = ALL_PROJECTS

    def attach(self, ctx) -> None:
        self.ctx = ctx
        ctx.activeProjectChanged.connect(lambda *_: self.refresh())
        ctx.projectsChanged.connect(self.refresh)
        self.refresh()

    def open_menu(self) -> None:
        self.menu.popup(self.mapToGlobal(QPoint(0, self.height() + 4)))

    def refresh(self) -> None:
        pr = self.ctx.active_project() if self.ctx else None
        text = pr["name"] if pr else ALL_PROJECTS
        self._name_text = text
        fm = QFontMetrics(self.name.font())
        self.name.setText(fm.elidedText(text, Qt.TextElideMode.ElideRight, 190))
        self.name.setToolTip(plain_tip(text) if self.name.text() != text else "")
        self.dot.set_color(pr["color"] if pr else None)
        self.setFixedWidth(min(fm.horizontalAdvance(text), 190) + 12 + 10 + 8 + 14 + 8 + 12 + 14)
        repolish(self)

    def _fill(self) -> None:
        from .. import project_actions as pa

        ctx = self.ctx
        projects = ctx.repo.list_projects() if ctx else []
        _projects_menu(self.menu, projects, ctx.active_project_id if ctx else None, ctx.set_active_project,
                       True, lambda: pa.new_project(ctx, self.window(), activate=True),
                       lambda: ctx.navigate("projects"))


class ProjectSelector(QPushButton):
    """Inline "Saving to: <chip>" control. Holds a project id; the menu lists active projects."""
    changed = Signal(object)   # project id or None

    def __init__(self, ctx, allow_all: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._allow_all = allow_all
        self.project_id: int | None = None
        self.setProperty("pill", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(32)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 8, 0)
        lay.setSpacing(8)
        self.dot = _Dot(None, 10)
        lay.addWidget(self.dot)
        self.name = QLabel("Choose a project")
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setStyleSheet("font-weight: 600; background: transparent;")
        lay.addWidget(self.name)
        chev = QLabel()
        chev.setPixmap(icons.pixmap("chevron-down", "text_faint", 14))
        theme.on_change(lambda *_: chev.setPixmap(icons.pixmap("chevron-down", "text_faint", 14)), chev)
        lay.addWidget(chev)
        self.menu = QMenu(self)
        self.menu.aboutToShow.connect(self._fill)
        self.clicked.connect(lambda: self.menu.popup(self.mapToGlobal(QPoint(0, self.height() + 4))))

    def set_project(self, project_id: int | None, emit: bool = False) -> None:
        pr = self.ctx.repo.get_project(project_id) if project_id is not None else None
        self.project_id = pr["id"] if pr else None
        text = pr["name"] if pr else "Choose a project"
        fm = QFontMetrics(self.name.font())
        self.name.setText(fm.elidedText(text, Qt.TextElideMode.ElideRight, 220))
        self.dot.set_color(pr["color"] if pr else None)
        self.setFixedWidth(min(fm.horizontalAdvance(text), 220) + 12 + 10 + 8 + 14 + 8 + 12 + 14)
        if emit:
            self.changed.emit(self.project_id)

    def _pick(self, pid: int | None) -> None:
        self.set_project(pid, emit=True)

    def _fill(self) -> None:
        from .. import project_actions as pa

        def new() -> None:
            pid = pa.new_project(self.ctx, self.window(), activate=False)
            if pid is not None:
                self._pick(pid)
        _projects_menu(self.menu, self.ctx.repo.list_projects(), self.project_id, self._pick, self._allow_all,
                       new, None)


__all__ = ["ALL_PROJECTS", "ColorPalette", "ProjectChip", "ProjectSelector", "ProjectSwitcher", "dot_icon",
           "paint_project_chip", "chip_width"]
