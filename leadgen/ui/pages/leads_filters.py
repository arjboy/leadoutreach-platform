"""Filter pills for the Leads page (Linear-style: each pill opens a small popover menu)."""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QDoubleSpinBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QToolButton, QVBoxLayout, QWidget,
    QWidgetAction,
)

from ...db.repo import PIPELINES, SCORES, STATUSES
from .. import icons, theme
from ..widgets.base import button, label, set_prop
from ..widgets.topbar import SearchField


class _Popover(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(6, 6, 6, 6)
        self.lay.setSpacing(6)


class FilterPill(QToolButton):
    """A pill button with a popover. Subclasses implement value()/set_value()/_build()."""
    changed = Signal()

    def __init__(self, title: str, icon: str) -> None:
        super().__init__()
        self.title = title
        self.icon_name = icon
        self.setProperty("pill", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu_ = QMenu(self)
        self.menu_.aboutToShow.connect(self._on_show)
        self.setMenu(self.menu_)
        self._refresh_label()
        theme.on_change(lambda *_: self._refresh_label(), self)

    def _on_show(self) -> None:
        pass

    def summary(self) -> str:
        return ""

    def _refresh_label(self) -> None:
        s = self.summary()
        self.setText(f"{self.title}: {s}" if s else self.title)
        active = bool(s)
        set_prop(self, "active", active)
        self.setIcon(icons.icon(self.icon_name, "accent_text" if active else "text_muted", 14))

    def emit_change(self) -> None:
        self._refresh_label()
        self.changed.emit()


class MultiPill(FilterPill):
    """Multi-select list with optional search; values provided by a callable (lazy)."""

    def __init__(self, title: str, icon: str, values: Callable[[], list[str]] | list[str], searchable: bool = False,
                 labels: dict[str, str] | None = None) -> None:
        self._selected: list[str] = []
        self._values_src = values
        self._labels = labels or {}
        super().__init__(title, icon)
        pop = _Popover()
        if searchable:
            self.search = SearchField(f"Filter {title.lower()}…")
            self.search.textChanged.connect(self._filter)
            pop.lay.addWidget(self.search)
        else:
            self.search = None
        self.list = QListWidget()
        self.list.setMinimumWidth(220)
        self.list.itemChanged.connect(self._item_changed)
        pop.lay.addWidget(self.list)
        clear = button("Clear", variant="ghost", size="sm")
        clear.clicked.connect(lambda: (self.set_value([]), self.menu_.close()))
        pop.lay.addWidget(clear, 0, Qt.AlignmentFlag.AlignRight)
        act = QWidgetAction(self.menu_)
        act.setDefaultWidget(pop)
        self.menu_.addAction(act)
        self._loading = False

    def _on_show(self) -> None:
        vals = self._values_src() if callable(self._values_src) else list(self._values_src)
        self._loading = True
        self.list.clear()
        for v in dict.fromkeys([*self._selected, *vals]):
            it = QListWidgetItem(self._labels.get(v, v))
            it.setData(Qt.ItemDataRole.UserRole, v)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if v in self._selected else Qt.CheckState.Unchecked)
            it.setSizeHint(QSize(200, 30))
            self.list.addItem(it)
        self.list.setFixedHeight(min(8, max(1, self.list.count())) * 31 + 6)
        self._loading = False
        if self.search:
            self.search.clear()
            self.search.setFocus()

    def _filter(self, text: str) -> None:
        t = text.lower()
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(bool(t) and t not in it.text().lower())

    def _item_changed(self, it: QListWidgetItem) -> None:
        if self._loading:
            return
        v = it.data(Qt.ItemDataRole.UserRole)
        if it.checkState() == Qt.CheckState.Checked and v not in self._selected:
            self._selected.append(v)
        elif it.checkState() != Qt.CheckState.Checked and v in self._selected:
            self._selected.remove(v)
        self.emit_change()

    def summary(self) -> str:
        sel = getattr(self, "_selected", [])
        if not sel:
            return ""
        first = self._labels.get(sel[0], sel[0])
        return first if len(sel) == 1 else f"{first} +{len(sel) - 1}"

    def value(self) -> list[str]:
        return list(self._selected)

    def set_value(self, v: list[str] | str | None, emit: bool = True) -> None:
        self._selected = [v] if isinstance(v, str) else list(v or [])
        if emit:
            self.emit_change()
        else:
            self._refresh_label()


class ContactPill(FilterPill):
    FIELDS = (("has_phone", "Phone"), ("has_website", "Website"), ("has_email", "Email"))

    def __init__(self) -> None:
        self._v: dict[str, bool | None] = {k: None for k, _ in self.FIELDS}
        super().__init__("Contact", "phone")
        self._actions: dict[tuple[str, Any], Any] = {}
        for key, name in self.FIELDS:
            self.menu_.addSection(name)
            for val, text in ((None, "Any"), (True, f"Has {name.lower()}"), (False, f"No {name.lower()}")):
                a = self.menu_.addAction(text)
                a.setCheckable(True)
                a.triggered.connect(lambda _=False, k=key, v=val: self._set(k, v))
                self._actions[(key, val)] = a
        self._sync()

    def _sync(self) -> None:
        for (k, val), a in self._actions.items():
            a.setChecked(self._v[k] is val)

    def _set(self, key: str, val: bool | None) -> None:
        self._v[key] = val
        self._sync()
        self.emit_change()

    def summary(self) -> str:
        v = getattr(self, "_v", {})
        parts = [("" if on else "no ") + name.lower() for k, name in self.FIELDS
                 if (on := v.get(k)) is not None]
        return ", ".join(parts)

    def value(self) -> dict[str, bool | None]:
        return dict(self._v)

    def set_value(self, v: dict[str, bool | None] | None, emit: bool = True) -> None:
        self._v = {k: (v or {}).get(k) for k, _ in self.FIELDS}
        self._sync()
        self.emit_change() if emit else self._refresh_label()


class RatingPill(FilterPill):
    def __init__(self) -> None:
        self._min: float | None = None
        self._max: float | None = None
        super().__init__("Rating", "star")
        pop = _Popover()
        pop.lay.addWidget(label("Google rating between", "small"))
        row = QHBoxLayout()
        self.lo = QDoubleSpinBox()
        self.hi = QDoubleSpinBox()
        for sb, v in ((self.lo, 0.0), (self.hi, 5.0)):
            sb.setRange(0.0, 5.0)
            sb.setSingleStep(0.1)
            sb.setDecimals(1)
            sb.setValue(v)
            sb.setFixedWidth(84)
        row.addWidget(self.lo)
        row.addWidget(QLabel("and"))
        row.addWidget(self.hi)
        pop.lay.addLayout(row)
        presets = QHBoxLayout()
        presets.setSpacing(6)
        for text, lo, hi in (("Under 4.0", 0.0, 3.9), ("4.0+", 4.0, 5.0), ("4.5+", 4.5, 5.0)):
            b = button(text, size="sm")
            b.clicked.connect(lambda _=False, a=lo, z=hi: (self.lo.setValue(a), self.hi.setValue(z)))
            presets.addWidget(b)
        pop.lay.addLayout(presets)
        foot = QHBoxLayout()
        clear = button("Clear", variant="ghost", size="sm")
        clear.clicked.connect(lambda: (self.set_value(None, None), self.menu_.close()))
        apply = button("Apply", variant="primary", size="sm")
        apply.clicked.connect(self._apply)
        foot.addWidget(clear)
        foot.addStretch(1)
        foot.addWidget(apply)
        pop.lay.addLayout(foot)
        act = QWidgetAction(self.menu_)
        act.setDefaultWidget(pop)
        self.menu_.addAction(act)

    def _apply(self) -> None:
        lo, hi = self.lo.value(), self.hi.value()
        self.set_value(lo if lo > 0 else None, hi if hi < 5 else None)
        self.menu_.close()

    def summary(self) -> str:
        lo, hi = getattr(self, "_min", None), getattr(self, "_max", None)
        if lo is None and hi is None:
            return ""
        if hi is None:
            return f"{lo:.1f}+"
        if lo is None:
            return f"up to {hi:.1f}"
        return f"{lo:.1f} to {hi:.1f}"

    def value(self) -> tuple[float | None, float | None]:
        return self._min, self._max

    def set_value(self, lo: float | None, hi: float | None, emit: bool = True) -> None:
        self._min, self._max = lo, hi
        self.lo.setValue(lo or 0.0)
        self.hi.setValue(5.0 if hi is None else hi)
        self.emit_change() if emit else self._refresh_label()


class FilterBar(QWidget):
    changed = Signal(dict)

    def __init__(self, repo) -> None:
        super().__init__()
        self.repo = repo
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        dv = lambda col: (lambda: self._distinct(col))  # noqa: E731
        self.city = MultiPill("City", "map-pin", dv("city"), searchable=True)
        self.niche = MultiPill("Niche", "building", dv("niche"), searchable=True)
        self.score = MultiPill("Score", "flame", list(SCORES))
        self.pipeline = MultiPill("Pipeline", "kanban", list(PIPELINES))
        self.status = MultiPill("Status", "activity", list(STATUSES), labels={s: s.capitalize() for s in STATUSES})
        self.contact = ContactPill()
        self.rating = RatingPill()
        self.pills = (self.city, self.niche, self.score, self.pipeline, self.status, self.contact, self.rating)
        for p in self.pills:
            p.changed.connect(self._emit)
            lay.addWidget(p)
        self.clear_btn = button("Clear filters", variant="ghost", size="sm")
        self.clear_btn.clicked.connect(self.clear)
        lay.addWidget(self.clear_btn)
        lay.addStretch(1)
        self._mute = False
        self.clear_btn.hide()

    def _distinct(self, col: str) -> list[str]:
        try:
            return self.repo.distinct_values(col)
        except Exception:
            return []

    def filters(self) -> dict[str, Any]:
        f: dict[str, Any] = {
            "city": self.city.value(), "niche": self.niche.value(), "score": self.score.value(),
            "pipeline": self.pipeline.value(), "status": self.status.value(),
        }
        f.update({k: v for k, v in self.contact.value().items() if v is not None})
        lo, hi = self.rating.value()
        if lo is not None:
            f["min_rating"] = lo
        if hi is not None:
            f["max_rating"] = hi
        return {k: v for k, v in f.items() if v not in (None, [], "")}

    def set_filters(self, f: dict[str, Any]) -> None:
        self._mute = True
        try:
            for key, pill in (("city", self.city), ("niche", self.niche), ("score", self.score),
                              ("pipeline", self.pipeline), ("status", self.status)):
                pill.set_value(f.get(key), emit=False)
            self.contact.set_value({k: f.get(k) for k in ("has_phone", "has_website", "has_email")}, emit=False)
            self.rating.set_value(f.get("min_rating"), f.get("max_rating"), emit=False)
        finally:
            self._mute = False
        self._emit()

    def clear(self) -> None:
        self.set_filters({})

    def _emit(self) -> None:
        if self._mute:
            return
        f = self.filters()
        self.clear_btn.setVisible(bool(f))
        self.changed.emit(f)
