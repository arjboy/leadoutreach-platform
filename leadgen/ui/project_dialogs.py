"""Styled dialogs for projects: create/edit, pick a destination, delete."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QRadioButton, QVBoxLayout, QWidget,
)

from . import icons, theme
from .widgets import StyledDialog, button, label
from .widgets.project import ALL_PROJECTS, ColorPalette, _Dot, dot_icon

ALL = "__all__"   # picker result meaning "All projects"


def _error_label() -> QLabel:
    lb = label("", None, wrap=True)
    lb.setStyleSheet(f"color: {theme.hex_('danger')};")
    lb.hide()
    return lb


class ProjectDialog(StyledDialog):
    """Create (``project=None``) or edit a project. Duplicate names show the repo's ValueError inline."""

    def __init__(self, parent, ctx, project: Any = None) -> None:
        editing = project is not None
        super().__init__(parent, "Edit project" if editing else "New project",
                         "Keep the leads for one client or niche together, so you can switch between them.",
                         icon="folder", width=480)
        self.ctx = ctx
        self.project = project
        self.result_id: int | None = None
        self.content.addWidget(label("Name", "caption"))
        self.name = QLineEdit(project["name"] if editing else "")
        self.name.setPlaceholderText("e.g. Restaurants for Spice Route")
        self.content.addWidget(self.name)
        self.content.addWidget(label("Client (optional)", "caption"))
        self.client = QLineEdit(project["client"] if editing else "")
        self.client.setPlaceholderText("Who is this for?")
        self.content.addWidget(self.client)
        self.content.addWidget(label("Description (optional)", "caption"))
        self.description = QPlainTextEdit(project["description"] if editing else "")
        self.description.setPlaceholderText("What are you looking for?")
        self.description.setFixedHeight(72)
        self.content.addWidget(self.description)
        self.content.addWidget(label("Colour", "caption"))
        default = project["color"] if editing else ctx.repo._next_color()
        self.palette = ColorPalette(value=default)
        self.content.addWidget(self.palette)
        self.error = _error_label()
        self.content.addWidget(self.error)
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = button("Save changes" if editing else "Create project", variant="primary")
        self.ok_btn.clicked.connect(self.submit)
        self.ok_btn.setDefault(True)
        self.buttons.addWidget(cancel)
        self.buttons.addWidget(self.ok_btn)
        self.name.textChanged.connect(self._on_text)
        self._on_text(self.name.text())

    def _on_text(self, text: str) -> None:
        self.ok_btn.setEnabled(bool(text.strip()))
        if not self.error.isHidden():
            self.error.hide()
            self.adjustSize()

    def submit(self) -> bool:
        repo = self.ctx.repo
        try:
            if self.project is None:
                self.result_id = repo.create_project(self.name.text(), self.client.text(),
                                                     self.description.toPlainText(), self.palette.value())
            else:
                repo.update_project(int(self.project["id"]), name=self.name.text(), client=self.client.text(),
                                    description=self.description.toPlainText(), color=self.palette.value())
                self.result_id = int(self.project["id"])
        except ValueError as exc:
            self.error.setText(str(exc))
            self.error.show()
            self.adjustSize()
            return False
        self.accept()
        return True

    @classmethod
    def run(cls, parent, ctx, project: Any = None) -> int | None:
        d = cls(parent, ctx, project)
        d.name.setFocus()
        d.name.selectAll()
        return d.result_id if d.exec() == QDialog.DialogCode.Accepted else None


class _Row(QWidget):
    def __init__(self, name: str, color: str | None, count: str) -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 8, 0)
        lay.setSpacing(10)
        lay.addWidget(_Dot(color, 10))
        t = label(name, None)
        t.setStyleSheet("font-weight: 500; background: transparent;")
        lay.addWidget(t, 1)
        self.count = label(count, "faint")
        self.count.setStyleSheet("background: transparent;")
        lay.addWidget(self.count)
        self.tick = QLabel()
        self.tick.setFixedSize(16, 16)
        self.tick.setStyleSheet("background: transparent;")
        self.tick.setPixmap(icons.pixmap("check-circle", "accent_text", 16))
        theme.on_change(lambda *_: self.tick.setPixmap(icons.pixmap("check-circle", "accent_text", 16)), self.tick)
        self.tick.hide()
        lay.addWidget(self.tick)

    def set_selected(self, on: bool) -> None:
        self.tick.setVisible(on)


class ProjectPickerDialog(StyledDialog):
    """Choose a project. Used for move / copy / import / legacy import / switching."""

    def __init__(self, parent, ctx, title: str, body: str = "", confirm_text: str = "Choose", exclude=(),
                 preselect: int | None = None, allow_all: bool = False, allow_new: bool = True,
                 icon: str = "folder") -> None:
        super().__init__(parent, title, body, icon, width=460)
        self.ctx = ctx
        self.exclude = {int(x) for x in exclude if x is not None}
        self.allow_all = allow_all
        self.selected: Any = None
        self.list = QListWidget()
        self.list.setSpacing(1)
        self.list.itemSelectionChanged.connect(self._on_select)
        self.list.itemDoubleClicked.connect(lambda *_: self.ok_btn.isEnabled() and self.accept())
        self.content.addWidget(self.list)
        self.empty = label("No other projects yet. Create one to continue.", "muted", wrap=True)
        self.content.addWidget(self.empty)
        if allow_new:
            self.new_btn = button("New project", "plus", "ghost", "sm")
            self.new_btn.clicked.connect(self._new)
            self.buttons.insertWidget(0, self.new_btn)
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = button(confirm_text, variant="primary")
        self.ok_btn.clicked.connect(self.accept)
        self.ok_btn.setDefault(True)
        self.ok_btn.setEnabled(False)
        self.buttons.addWidget(cancel)
        self.buttons.addWidget(self.ok_btn)
        self._fill(preselect)

    def _fill(self, select: int | None = None) -> None:
        self.list.clear()
        rows: list[tuple[Any, str, str | None, str]] = []
        if self.allow_all:
            rows.append((ALL, ALL_PROJECTS, None, ""))
        for pr in self.ctx.repo.list_projects():
            if pr["id"] in self.exclude:
                continue
            n = pr["lead_count"]
            rows.append((pr["id"], pr["name"], pr["color"], f"{n:,} lead{'s' if n != 1 else ''}"))
        for key, name, color, count in rows:
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.UserRole, key)
            it.setSizeHint(QSize(200, 38))
            self.list.addItem(it)
            self.list.setItemWidget(it, _Row(name, color, count))
        self.empty.setVisible(not rows)
        self.list.setVisible(bool(rows))
        self.list.setFixedHeight(min(6, max(1, len(rows))) * 40 + 8)
        target = select if select is not None else None
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == target:
                self.list.setCurrentRow(i)
                break
        else:
            if self.list.count() == 1:
                self.list.setCurrentRow(0)
        self.adjustSize()

    def _on_select(self) -> None:
        it = self.list.currentItem()
        self.selected = it.data(Qt.ItemDataRole.UserRole) if it else None
        for i in range(self.list.count()):
            row = self.list.itemWidget(self.list.item(i))
            if isinstance(row, _Row):
                row.set_selected(self.list.item(i) is it)
        self.ok_btn.setEnabled(it is not None)

    def _new(self) -> None:
        pid = ProjectDialog.run(self, self.ctx)
        if pid is not None:
            self.ctx.projects_changed()
            self._fill(pid)

    def choose(self, project_id: Any) -> None:
        """Programmatic selection (tests)."""
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == project_id:
                self.list.setCurrentRow(i)
                return

    @classmethod
    def ask(cls, parent, ctx, title: str, body: str = "", confirm_text: str = "Choose", **kw) -> tuple[bool, Any]:
        """Returns (accepted, project id | ALL | None)."""
        d = cls(parent, ctx, title, body, confirm_text, **kw)
        ok = d.exec() == QDialog.DialogCode.Accepted
        return ok, (d.selected if ok else None)


class DeleteProjectDialog(StyledDialog):
    """Delete a project that still has leads: move them elsewhere, or delete them with it."""

    def __init__(self, parent, ctx, project: Any) -> None:
        n = int(project["lead_count"])
        super().__init__(parent, f"Delete {project['name']}?",
                         f"This project has {n:,} lead{'s' if n != 1 else ''}. Choose what happens to "
                         f"{'it' if n == 1 else 'them'}.", "trash", "danger", width=480)
        self.ctx = ctx
        self.project = project
        self.group = QButtonGroup(self)
        self.others = [p for p in ctx.repo.list_projects() if p["id"] != project["id"]]
        self.move_radio = QRadioButton("Move the leads to another project")
        self.delete_radio = QRadioButton("Delete the leads too (this can't be undone)")
        self.group.addButton(self.move_radio)
        self.group.addButton(self.delete_radio)
        self.dest = QComboBox()
        for p in self.others:
            self.dest.addItem(dot_icon(p["color"]), p["name"], p["id"])
        col = QVBoxLayout()
        col.setSpacing(8)
        if self.others:
            col.addWidget(self.move_radio)
            row = QHBoxLayout()
            row.setContentsMargins(26, 0, 0, 0)
            row.addWidget(self.dest)
            col.addLayout(row)
            col.addWidget(label("Leads that already exist in that project are merged into the existing ones.",
                                "faint", wrap=True))
            self.move_radio.setChecked(True)
        else:
            self.delete_radio.setChecked(True)
            self.move_radio.hide()
            self.dest.hide()
        col.addSpacing(4)
        col.addWidget(self.delete_radio)
        self.content.addLayout(col)
        self.move_radio.toggled.connect(lambda on: self.dest.setEnabled(on))
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = button("Delete project", variant="danger")
        self.ok_btn.clicked.connect(self.accept)
        self.buttons.addWidget(cancel)
        self.buttons.addWidget(self.ok_btn)

    def choice(self) -> tuple[str, int | None]:
        if self.move_radio.isChecked() and self.others:
            return "move", int(self.dest.currentData())
        return "delete", None

    @classmethod
    def ask(cls, parent, ctx, project: Any) -> tuple[str, int | None] | None:
        d = cls(parent, ctx, project)
        return d.choice() if d.exec() == QDialog.DialogCode.Accepted else None
