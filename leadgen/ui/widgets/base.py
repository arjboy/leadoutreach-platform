"""Small building blocks shared by every widget/page."""
from __future__ import annotations

from typing import Iterable

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QLayout, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget, QWidgetItem,
)

from .. import icons, theme


def repolish(w: QWidget) -> None:
    s = w.style()
    s.unpolish(w)
    s.polish(w)
    w.update()


def set_prop(w: QWidget, name: str, value) -> None:
    if w.property(name) != value:
        w.setProperty(name, value)
        repolish(w)


def plain_tip(text: str) -> str:
    """Tooltip text that Qt will not treat as HTML (tooltips auto-detect rich text). Lead/project names are untrusted:
    a zero-width space after '<' breaks any tag while looking identical."""
    return (text or "").replace("<", "<" + chr(0x200B))


def label(text: str = "", role: str | None = None, wrap: bool = False, selectable: bool = False,
          rich: bool = False) -> QLabel:
    """QLabel that shows ``text`` literally. QLabel would otherwise auto-detect HTML, and lead names, notes, cities and
    project names come from scraped/imported data. Pass ``rich=True`` only for our own fixed markup."""
    lb = QLabel(text)
    lb.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
    if role:
        lb.setProperty("role", role)
    if role in ("display", "h1"):
        f = theme.font(role)
        lb.setFont(f)
    lb.setWordWrap(wrap)
    if selectable:
        lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return lb


def button(text: str = "", icon: str | None = None, variant: str | None = None, size: str | None = None,
           tooltip: str | None = None, icon_role: str | None = None) -> QPushButton:
    b = QPushButton(text)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if variant:
        b.setProperty("variant", variant)
    if size:
        b.setProperty("size", size)
    if icon:
        role = icon_role or ("on_accent" if variant == "primary" else "text" if variant not in ("ghost",) else
                             "text_muted")
        if variant == "danger":
            role = "#FFFFFF"
        icons.bind(b, icon, role, 16 if size != "sm" else 14, active=None if variant == "primary" else "text")
    if not text and icon:
        b.setProperty("icononly", True)
    if tooltip:
        b.setToolTip(tooltip)
    return b


class ElidedLabel(QLabel):
    """Single-line label that ends in an ellipsis instead of clipping or forcing width."""

    def __init__(self, text: str = "", role: str | None = None) -> None:
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        if role:
            self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setToolTip(plain_tip(text))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(24, super().minimumSizeHint().height())

    def paintEvent(self, _e) -> None:  # noqa: N802
        from PySide6.QtGui import QPainter

        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        p.setFont(self.font())
        txt = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), txt)
        p.end()


class LayoutButton(QPushButton):
    """A QPushButton that hosts a child layout and sizes itself from it.

    Plain QPushButton ignores child layouts in sizeHint and the global QSS min-height would
    otherwise squash rows like 'icon + title + subtitle'."""

    def __init__(self, height: int | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._h = height
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        lay = self.layout()
        s = lay.sizeHint() if lay is not None else super().sizeHint()
        if self._h:
            s.setHeight(self._h)
        return s

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, self.sizeHint().height())


def popup_menu(btn: QWidget, menu) -> None:
    """Show ``menu`` under ``btn`` on click (avoids setMenu's reserved arrow space)."""
    def show() -> None:
        menu.popup(btn.mapToGlobal(QPoint(0, btn.height() + 4)))
    btn.clicked.connect(show)


def hbox(*items, spacing: int = 8, margins: tuple[int, int, int, int] = (0, 0, 0, 0)) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    _fill(lay, items)
    return lay


def vbox(*items, spacing: int = 8, margins: tuple[int, int, int, int] = (0, 0, 0, 0)) -> QVBoxLayout:
    lay = QVBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    _fill(lay, items)
    return lay


def _fill(lay, items: Iterable) -> None:
    for it in items:
        if it is None:
            continue
        if it == "stretch":
            lay.addStretch(1)
        elif isinstance(it, int):
            lay.addSpacing(it)
        elif isinstance(it, QLayout):
            lay.addLayout(it)
        else:
            lay.addWidget(it)


def divider(orientation: str = "h") -> QFrame:
    f = QFrame()
    f.setProperty("divider", orientation)
    return f


def apply_shadow(w: QWidget, level: str = "md") -> QGraphicsDropShadowEffect:
    eff = QGraphicsDropShadowEffect(w)

    def upd(*_):
        blur, y, a = theme.shadow(level)
        eff.setBlurRadius(blur)
        eff.setOffset(0, y)
        eff.setColor(QColor(0, 0, 0, a))

    upd()
    theme.on_change(upd, eff)
    w.setGraphicsEffect(eff)
    return eff


class Card(QFrame):
    """Rounded surface. Optional header row with title/subtitle and right-side actions."""

    def __init__(self, title: str | None = None, subtitle: str | None = None, parent: QWidget | None = None,
                 padding: int = 20, spacing: int = 12) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(padding, padding - 2, padding, padding)
        self._lay.setSpacing(spacing)
        self.header = None
        self.actions = None
        if title is not None:
            self.header = QHBoxLayout()
            self.header.setSpacing(8)
            tcol = QVBoxLayout()
            tcol.setSpacing(2)
            self.title_label = label(title, "h3")
            tcol.addWidget(self.title_label)
            if subtitle:
                self.subtitle_label = label(subtitle, "small")
                tcol.addWidget(self.subtitle_label)
            self.header.addLayout(tcol, 1)
            self.actions = QHBoxLayout()
            self.actions.setSpacing(6)
            self.header.addLayout(self.actions)
            self._lay.addLayout(self.header)

    def body(self) -> QVBoxLayout:
        return self._lay

    def add(self, w, stretch: int = 0) -> None:
        if isinstance(w, QLayout):
            self._lay.addLayout(w, stretch)
        else:
            self._lay.addWidget(w, stretch)

    def add_action(self, w: QWidget) -> None:
        if self.actions is not None:
            self.actions.addWidget(w)


class Segmented(QFrame):
    """Pill-style segmented control."""
    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], value: str | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Segmented")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        for key, text in options:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(b)
            self._buttons[key] = b
            lay.addWidget(b)
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
        if value is None and options:
            value = options[0][0]
        self.set_value(value)

    def set_value(self, key: str | None) -> None:
        if key in self._buttons:
            self._buttons[key].setChecked(True)

    def value(self) -> str | None:
        for k, b in self._buttons.items():
            if b.isChecked():
                return k
        return None


class FlowLayout(QLayout):
    """Wrapping layout used for chip lists."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def insertWidget(self, index: int, w: QWidget) -> None:  # noqa: N802
        self.addChildWidget(w)
        self._items.insert(index, QWidgetItem(w))
        self.invalidate()

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i: int):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i: int):  # noqa: N802
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, w: int) -> int:  # noqa: N802
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return s + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do(self, rect: QRect, test: bool) -> int:
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = r.x(), r.y(), 0
        for it in self._items:
            if it.widget() is not None and not it.widget().isVisibleTo(self.parentWidget()) and \
                    self.parentWidget() is not None and self.parentWidget().isVisible():
                continue
            hint = it.sizeHint()
            nx = x + hint.width() + self._sp
            if nx - self._sp > r.right() + 1 and line_h > 0:
                x = r.x()
                y += line_h + self._sp
                nx = x + hint.width() + self._sp
                line_h = 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x = nx
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()


def expanding(w: QWidget, h: bool = True, v: bool = False) -> QWidget:
    w.setSizePolicy(QSizePolicy.Policy.Expanding if h else QSizePolicy.Policy.Preferred,
                    QSizePolicy.Policy.Expanding if v else QSizePolicy.Policy.Preferred)
    return w
