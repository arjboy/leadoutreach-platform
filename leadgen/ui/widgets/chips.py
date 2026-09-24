"""Chip and TagInput."""
from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QRectF, QSize, QStringListModel, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import QCompleter, QFrame, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from .. import icons, theme
from .base import FlowLayout, repolish


class Chip(QWidget):
    """Removable chip. role='neutral' draws an outlined chip; any other role a soft filled one."""
    removed = Signal(str)
    clicked = Signal(str)

    def __init__(self, text: str, removable: bool = True, role: str = "neutral", parent=None) -> None:
        super().__init__(parent)
        self._text, self._removable, self._role = text, removable, role
        self._hover_x = False
        self._hover = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        theme.on_change(lambda *_: self.update(), self)

    def text(self) -> str:
        return self._text

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(theme.font("small"))
        return QSize(fm.horizontalAdvance(self._text) + (34 if self._removable else 20), 26)

    def _xrect(self) -> QRectF:
        return QRectF(self.width() - 22, (self.height() - 16) / 2, 16, 16)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        hx = self._removable and self._xrect().contains(e.position())
        if hx != self._hover_x:
            self._hover_x = hx
            self.update()

    def enterEvent(self, _e) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = self._hover_x = False
        self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self._removable and self._xrect().adjusted(-3, -3, 3, 3).contains(e.position()):
            self.removed.emit(self._text)
        else:
            self.clicked.emit(self._text)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 7, 7)
        if self._role == "neutral":
            p.fillPath(path, theme.c("hover") if self._hover else theme.c("surface_alt"))
            p.setPen(theme.c("border_strong"))
            p.drawPath(path)
            fg = "text"
        else:
            p.fillPath(path, theme.c(theme.soft_role(self._role)))
            fg = theme.fg_role(self._role)
        p.setFont(theme.font("small"))
        p.setPen(theme.c(fg))
        p.drawText(r.adjusted(10, 0, -(24 if self._removable else 10), 0),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text)
        if self._removable:
            xr = self._xrect()
            if self._hover_x:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.c("pressed"))
                p.drawRoundedRect(xr, 4, 4)
            p.drawPixmap(int(xr.x() + 2), int(xr.y() + 2), icons.pixmap("x", "text" if self._hover_x else "text_faint", 12))
        p.end()


class TagInput(QFrame):
    """Chip entry: type and press Enter/comma to add, Backspace on empty removes the last chip.
    Pasting a comma/newline separated list adds them all."""
    changed = Signal(list)

    def __init__(self, placeholder: str = "Type and press Enter", suggestions: list[str] | None = None,
                 role: str = "neutral", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("TagInput")
        self._role = role
        self._tags: list[str] = []
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 5, 6, 5)
        self._flow = FlowLayout(spacing=6)
        outer.addLayout(self._flow)
        self.edit = QLineEdit()
        self.edit.setProperty("bare", True)
        self.edit.setPlaceholderText(placeholder)
        self._placeholder = placeholder
        self.edit.setMinimumWidth(self._placeholder_w())
        self.edit.installEventFilter(self)
        self.edit.returnPressed.connect(self._commit)
        self.edit.textEdited.connect(self._on_text)
        self._flow.addWidget(self.edit)
        self._placeholder = placeholder
        if suggestions:
            self.set_suggestions(suggestions)
        self._restyle()
        theme.on_change(lambda *_: self._restyle(), self)

    def _placeholder_w(self) -> int:
        return max(140, self.edit.fontMetrics().horizontalAdvance(self._placeholder) + 28)

    def _restyle(self) -> None:
        pal = theme.palette()
        self.setStyleSheet(
            f"QFrame#TagInput {{ background: {pal['surface']}; border: 1px solid {pal['border']}; border-radius: 8px; }}"
            f"QFrame#TagInput[focus=\"true\"] {{ border-color: {pal['focus']}; }}"
        )

    def set_suggestions(self, items: list[str]) -> None:
        comp = QCompleter(QStringListModel(sorted(set(items))), self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.activated.connect(lambda s: (self.add(s), self.edit.clear()))
        self.edit.setCompleter(comp)

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.edit:
            if ev.type() == QEvent.Type.KeyPress:
                if ev.key() == Qt.Key.Key_Backspace and not self.edit.text() and self._tags:
                    self.remove(self._tags[-1])
                    return True
                if ev.key() in (Qt.Key.Key_Comma, Qt.Key.Key_Tab) and self.edit.text().strip():
                    self._commit()
                    return True
            elif ev.type() == QEvent.Type.FocusIn:
                self.setProperty("focus", True)
                repolish(self)
            elif ev.type() == QEvent.Type.FocusOut:
                self.setProperty("focus", False)
                repolish(self)
                if self.edit.text().strip():
                    self._commit()
        return super().eventFilter(obj, ev)

    def mousePressEvent(self, _e) -> None:  # noqa: N802
        self.edit.setFocus()

    def _on_text(self, text: str) -> None:
        if re.search(r"[,\n;]", text):
            parts = re.split(r"[,\n;]", text)
            for part in parts[:-1]:
                self.add(part)
            self.edit.setText(parts[-1])

    def _commit(self) -> None:
        self.add(self.edit.text())
        self.edit.clear()

    def add(self, text: str) -> bool:
        t = " ".join(str(text).split())
        if not t or t.lower() in (x.lower() for x in self._tags):
            return False
        self._tags.append(t)
        chip = Chip(t, role=self._role)
        chip.removed.connect(self.remove)
        self._flow.insertWidget(len(self._tags) - 1, chip)
        chip.show()
        self._after_change()
        return True

    def remove(self, text: str) -> None:
        if text not in self._tags:
            return
        idx = self._tags.index(text)
        self._tags.pop(idx)
        item = self._flow.takeAt(idx)
        if item and item.widget():
            item.widget().deleteLater()
        self._after_change()

    def _after_change(self) -> None:
        self.edit.setPlaceholderText("" if self._tags else self._placeholder)
        self.edit.setMinimumWidth(80 if self._tags else self._placeholder_w())
        self._flow.invalidate()
        self.updateGeometry()
        self.changed.emit(list(self._tags))

    def tags(self) -> list[str]:
        return list(self._tags)

    def set_tags(self, tags: list[str]) -> None:
        for t in list(self._tags):
            self.remove(t)
        for t in tags:
            self.add(t)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, w: int) -> int:  # noqa: N802
        return max(34, self._flow.heightForWidth(w - 12) + 10)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(260, self.heightForWidth(max(260, self.width())))
