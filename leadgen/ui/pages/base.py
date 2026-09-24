"""Page base class: consistent header, padding and lifecycle hooks."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ..widgets.base import label

PAGE_MARGIN_H = 32
PAGE_MARGIN_V = 24


class Page(QWidget):
    """Subclasses fill ``self.body`` (a QVBoxLayout). ``scroll=True`` wraps content in a scroll area."""

    key = ""

    def __init__(self, ctx, title: str, subtitle: str = "", scroll: bool = False, max_width: int | None = None) -> None:
        super().__init__()
        self.ctx = ctx
        self.setObjectName("Page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        inner = QWidget()
        inner.setObjectName("Page")
        inner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._inner = inner
        if scroll:
            sa = QScrollArea()
            sa.setObjectName("PageScroll")
            sa.setWidgetResizable(True)
            sa.setFrameShape(QFrame.Shape.NoFrame)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            sa.setWidget(inner)
            outer.addWidget(sa)
            self.scroll_area = sa
        else:
            outer.addWidget(inner)
            self.scroll_area = None
        wrap = QHBoxLayout(inner)
        wrap.setContentsMargins(PAGE_MARGIN_H, PAGE_MARGIN_V, PAGE_MARGIN_H, PAGE_MARGIN_V)
        col = QWidget()
        if max_width:
            col.setMaximumWidth(max_width)
        wrap.addWidget(col, 1 if not max_width else 0)
        if max_width:
            wrap.setAlignment(col, Qt.AlignmentFlag.AlignHCenter)
        self.body = QVBoxLayout(col)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(20)
        head = QHBoxLayout()
        head.setSpacing(8)
        tcol = QVBoxLayout()
        tcol.setSpacing(4)
        self.title_label = label(title, "h1")
        tcol.addWidget(self.title_label)
        self.subtitle_label = label(subtitle, "muted", wrap=True)
        self.subtitle_label.setVisible(bool(subtitle))
        tcol.addWidget(self.subtitle_label)
        head.addLayout(tcol, 1)
        self.header_actions = QHBoxLayout()
        self.header_actions.setSpacing(8)
        head.addLayout(self.header_actions)
        head.setAlignment(self.header_actions, Qt.AlignmentFlag.AlignTop)
        self.body.addLayout(head)

    # lifecycle hooks -------------------------------------------------------
    def on_show(self) -> None:
        """Called every time the page becomes current."""

    def on_navigate(self, payload: dict[str, Any]) -> None:
        """Called when navigated to with a payload (e.g. filters)."""

    def focus_search(self) -> bool:
        return False

    def export(self) -> bool:
        return False

    def commands(self) -> list:
        """Extra command-palette entries: list[Command]."""
        return []
