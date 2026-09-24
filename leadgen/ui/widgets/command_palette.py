"""Ctrl+K command palette overlay."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEvent, QRectF, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QFrame, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from .. import icons, theme
from .base import apply_shadow
from .topbar import SearchField


@dataclass
class Command:
    title: str
    section: str
    icon: str
    run: Callable[[], None]
    shortcut: str = ""
    keywords: str = ""


def fuzzy_score(query: str, text: str) -> int | None:
    """Higher is better; None = no match. Prefix > word start > substring > subsequence."""
    q, t = query.lower().strip(), text.lower()
    if not q:
        return 0
    if t.startswith(q):
        return 1000 - len(t)
    if f" {q}" in f" {t}":
        return 800 - f" {t}".find(f" {q}") - len(t) // 2
    if q in t:
        return 600 - t.find(q) - len(t) // 2
    i = 0
    for ch in t:
        if i < len(q) and ch == q[i]:
            i += 1
    return 200 - len(t) if i == len(q) else None


class _Delegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), 38)

    def paint(self, p: QPainter, option, index) -> None:
        cmd: Command = index.data(Qt.ItemDataRole.UserRole)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect).adjusted(4, 1, -4, -1)
        if option.state & QStyle.StateFlag.State_Selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.c("hover"))
            p.drawRoundedRect(r, 7, 7)
        p.drawPixmap(int(r.x() + 12), int(r.center().y() - 8), icons.pixmap(cmd.icon, "text_muted", 16))
        p.setFont(theme.font("body"))
        p.setPen(theme.c("text"))
        p.drawText(r.adjusted(40, 0, -140, 0), Qt.AlignmentFlag.AlignVCenter, cmd.title)
        p.setFont(theme.font("small"))
        p.setPen(theme.c("text_faint"))
        right = cmd.shortcut or cmd.section
        p.drawText(r.adjusted(0, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, right)
        p.restore()


class CommandPalette(QWidget):
    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.host = host
        self._commands: list[Command] = []
        self.card = QFrame(self)
        self.card.setObjectName("Overlay")
        apply_shadow(self.card, "lg")
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        self.input = SearchField("Type a command or jump to a page…", "Esc")
        self.input.setMinimumHeight(40)
        self.input.textChanged.connect(self._filter)
        self.input.installEventFilter(self)
        lay.addWidget(self.input)
        self.list = QListWidget()
        self.list.setItemDelegate(_Delegate(self.list))
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.list.itemActivated.connect(self._run_item)
        self.list.itemClicked.connect(self._run_item)
        lay.addWidget(self.list)
        host.installEventFilter(self)
        self.hide()

    def set_commands(self, cmds: list[Command]) -> None:
        self._commands = list(cmds)

    def open(self) -> None:
        self.setGeometry(self.host.rect())
        w = min(580, self.host.width() - 48)
        self.card.setFixedWidth(w)
        self.input.clear()
        self._filter("")
        self.card.adjustSize()
        self.card.move((self.width() - w) // 2, max(56, int(self.height() * 0.14)))
        self.show()
        self.raise_()
        self.input.setFocus()

    def close_palette(self) -> None:
        self.hide()

    def visible_titles(self) -> list[str]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole).title for i in range(self.list.count())]

    def _filter(self, text: str) -> None:
        self.list.clear()
        scored = []
        for i, c in enumerate(self._commands):
            s = fuzzy_score(text, f"{c.title} {c.keywords}") if text else 0
            if s is not None:
                scored.append((-s, i, c))
        scored.sort()
        for _, _, c in scored[:12]:
            it = QListWidgetItem(c.title)
            it.setData(Qt.ItemDataRole.UserRole, c)
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)
        self.list.setFixedHeight(min(12, max(1, self.list.count())) * 38 + 6)
        self.card.adjustSize()

    def _run_item(self, item: QListWidgetItem) -> None:
        cmd: Command = item.data(Qt.ItemDataRole.UserRole)
        self.hide()
        cmd.run()

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.input and ev.type() == QEvent.Type.KeyPress:
            k = ev.key()
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                row = self.list.currentRow() + (1 if k == Qt.Key.Key_Down else -1)
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, row)))
                return True
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                it = self.list.currentItem()
                if it:
                    self._run_item(it)
                return True
            if k == Qt.Key.Key_Escape:
                self.hide()
                return True
        if obj is self.host and ev.type() == QEvent.Type.Resize and self.isVisible():
            self.setGeometry(self.host.rect())
        return False

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if not self.card.geometry().contains(e.position().toPoint()):
            self.hide()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), theme.c("scrim"))
        p.end()
