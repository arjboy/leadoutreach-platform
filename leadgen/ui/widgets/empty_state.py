"""Empty states with small QPainter illustrations (no bitmaps)."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .. import theme
from .base import button, label


def _pin(p: QPainter, cx: float, tip_y: float, size: float, role: str, outline: bool = False) -> None:
    """Map pin whose tip touches (cx, tip_y)."""
    r = size / 2
    cy = tip_y - size * 1.05
    path = QPainterPath()
    path.moveTo(cx, tip_y)
    path.cubicTo(QPointF(cx - r * 0.35, tip_y - size * 0.35), QPointF(cx - r, cy + r * 0.6), QPointF(cx - r, cy))
    path.arcTo(QRectF(cx - r, cy - r, 2 * r, 2 * r), 180, -180)
    path.cubicTo(QPointF(cx + r, cy + r * 0.6), QPointF(cx + r * 0.35, tip_y - size * 0.35), QPointF(cx, tip_y))
    if outline:
        p.setPen(QPen(theme.c(role), 1.6))
        p.setBrush(theme.c("surface"))
    else:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c(role))
    p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(theme.c("surface") if not outline else theme.c(role))
    p.drawEllipse(QPointF(cx, cy), r * 0.38, r * 0.38)


class Illustration(QWidget):
    KINDS = ("map", "table", "search", "shield", "engine", "history", "projects")

    def __init__(self, kind: str = "map", parent=None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.setFixedSize(176, 128)
        theme.on_change(lambda *_: self.update(), self)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        glow = QRadialGradient(QPointF(w / 2, h / 2 + 4), min(w, h) / 2)
        glow.setColorAt(0, theme.c("accent", 0.16))
        glow.setColorAt(1, theme.c("accent", 0.0))
        p.fillRect(self.rect(), glow)
        getattr(self, f"_draw_{self.kind}", self._draw_map)(p, w, h)
        p.end()

    def _tile(self, p: QPainter, r: QRectF, radius: float = 12) -> None:
        p.setPen(QPen(theme.c("border_strong"), 1.2))
        p.setBrush(theme.c("surface"))
        p.drawRoundedRect(r, radius, radius)

    def _draw_map(self, p: QPainter, w: int, h: int) -> None:
        tile = QRectF(24, 26, w - 48, h - 40)
        self._tile(p, tile)
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(tile, 12, 12)
        p.setClipPath(clip)
        # streets
        p.setPen(QPen(theme.c("chart_grid"), 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.drawLine(QPointF(tile.left(), tile.top() + 30), QPointF(tile.right(), tile.top() + 52))
        p.drawLine(QPointF(tile.left() + 44, tile.top()), QPointF(tile.left() + 70, tile.bottom()))
        p.setPen(QPen(theme.c("chart_grid"), 4))
        p.drawLine(QPointF(tile.left() + 96, tile.top()), QPointF(tile.right(), tile.bottom() - 18))
        # park block
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c("success", 0.14))
        p.drawRoundedRect(QRectF(tile.right() - 34, tile.top() + 6, 26, 20), 4, 4)
        p.restore()
        _pin(p, tile.left() + 28, tile.top() + 64, 14, "neutral", outline=True)
        _pin(p, tile.right() - 24, tile.top() + 78, 12, "neutral", outline=True)
        _pin(p, w / 2 + 6, tile.top() + 42, 28, "accent")

    def _draw_table(self, p: QPainter, w: int, h: int) -> None:
        tile = QRectF(22, 20, w - 44, h - 36)
        self._tile(p, tile)
        for i in range(4):
            y = tile.top() + 16 + i * 20
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.c("accent") if i == 0 else theme.c("border_strong"))
            p.drawEllipse(QPointF(tile.left() + 18, y + 4), 4, 4)
            p.setBrush(theme.c("skeleton_hi") if i else theme.c("accent", 0.35))
            p.drawRoundedRect(QRectF(tile.left() + 30, y, 56 - i * 6, 8), 4, 4)
            p.setBrush(theme.c("skeleton"))
            p.drawRoundedRect(QRectF(tile.left() + 96, y, 26, 8), 4, 4)
        self._lens(p, QPointF(w - 44, h - 30))

    def _lens(self, p: QPainter, c: QPointF, r: float = 16) -> None:
        p.setPen(QPen(theme.c("text_muted"), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(theme.c("surface"))
        p.drawEllipse(c, r, r)
        p.drawLine(QPointF(c.x() + r * 0.72, c.y() + r * 0.72), QPointF(c.x() + r * 1.4, c.y() + r * 1.4))

    def _draw_search(self, p: QPainter, w: int, h: int) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        for i, (x, y) in enumerate(((44, 40), (70, 84), (112, 36), (132, 80), (92, 58))):
            p.setBrush(theme.c("accent") if i == 4 else theme.c("border_strong"))
            p.drawEllipse(QPointF(x, y), 5 if i == 4 else 4, 5 if i == 4 else 4)
        self._lens(p, QPointF(92, 58), 24)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c("accent"))
        p.drawEllipse(QPointF(92, 58), 5, 5)

    def _draw_shield(self, p: QPainter, w: int, h: int) -> None:
        cx = w / 2
        path = QPainterPath()
        path.moveTo(cx, 16)
        path.cubicTo(QPointF(cx + 22, 26), QPointF(cx + 34, 26), QPointF(cx + 38, 28))
        path.lineTo(cx + 38, 64)
        path.cubicTo(QPointF(cx + 38, 90), QPointF(cx + 16, 104), QPointF(cx, 112))
        path.cubicTo(QPointF(cx - 16, 104), QPointF(cx - 38, 90), QPointF(cx - 38, 64))
        path.lineTo(cx - 38, 28)
        path.cubicTo(QPointF(cx - 34, 26), QPointF(cx - 22, 26), QPointF(cx, 16))
        p.setPen(QPen(theme.c("border_strong"), 1.4))
        p.setBrush(theme.c("surface"))
        p.drawPath(path)
        p.setPen(QPen(theme.c("accent"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline([QPointF(cx - 13, 64), QPointF(cx - 3, 74), QPointF(cx + 15, 54)])

    def _draw_engine(self, p: QPainter, w: int, h: int) -> None:
        tile = QRectF(30, 28, w - 60, h - 48)
        self._tile(p, tile)
        p.setPen(Qt.PenStyle.NoPen)
        for i, x in enumerate((tile.left() + 14, tile.left() + 26, tile.left() + 38)):
            p.setBrush(theme.c("border_strong"))
            p.drawEllipse(QPointF(x, tile.top() + 12), 3.5, 3.5)
        p.setPen(QPen(theme.c("border"), 1))
        p.drawLine(QPointF(tile.left(), tile.top() + 24), QPointF(tile.right(), tile.top() + 24))
        cx, cy = tile.center().x(), tile.center().y() + 10
        p.setPen(QPen(theme.c("warning"), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx, cy - 12), QPointF(cx, cy + 2))
        p.drawPoint(QPointF(cx, cy + 10))

    def _draw_projects(self, p: QPainter, w: int, h: int) -> None:
        """Three stacked project cards, each with its own colour bar."""
        cols = ("info", "success", "accent")
        for i, role in enumerate(cols):
            tile = QRectF(30 + i * 14, 20 + (2 - i) * 12, w - 88, 50)
            self._tile(p, tile, 10)
            clip = QPainterPath()
            clip.addRoundedRect(tile, 10, 10)
            p.save()
            p.setClipPath(clip)
            p.fillRect(QRectF(tile.left(), tile.top(), tile.width(), 5), theme.c(role))
            p.restore()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.c(role, 0.2))
            p.drawRoundedRect(QRectF(tile.left() + 10, tile.top() + 14, 22, 22), 6, 6)
            p.setBrush(theme.c("skeleton_hi") if i < 2 else theme.c("border_strong"))
            p.drawRoundedRect(QRectF(tile.left() + 40, tile.top() + 17, 44 - i * 4, 7), 3.5, 3.5)
            p.setBrush(theme.c("skeleton"))
            p.drawRoundedRect(QRectF(tile.left() + 40, tile.top() + 29, 26, 6), 3, 3)

    def _draw_history(self, p: QPainter, w: int, h: int) -> None:
        cx, cy = w / 2, h / 2 + 4
        p.setPen(QPen(theme.c("border_strong"), 1.4))
        p.setBrush(theme.c("surface"))
        p.drawEllipse(QPointF(cx, cy), 40, 40)
        p.setPen(QPen(theme.c("accent"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx, cy), QPointF(cx, cy - 22))
        p.drawLine(QPointF(cx, cy), QPointF(cx + 15, cy + 9))


class EmptyState(QWidget):
    def __init__(self, title: str, body: str = "", kind: str = "map",
                 action: tuple[str, Callable[[], None]] | None = None,
                 secondary: tuple[str, Callable[[], None]] | None = None,
                 action_icon: str | None = None, compact: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(0)
        lay.addStretch(1)
        self.art = Illustration(kind)
        if compact:
            self.art.setFixedSize(132, 96)
        lay.addWidget(self.art, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(16)
        self.title = label(title, "h2")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title, 0, Qt.AlignmentFlag.AlignHCenter)
        if body:
            lay.addSpacing(6)
            self.body = label(body, "muted", wrap=True)
            self.body.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.body.setFixedWidth(360 if compact else 420)
            # aligned layout items ignore heightForWidth; pin the wrapped height explicitly
            self.body.setMinimumHeight(self.body.heightForWidth(self.body.width()) + 2)
            lay.addWidget(self.body, 0, Qt.AlignmentFlag.AlignHCenter)
        self.buttons: list = []
        if action or secondary:
            lay.addSpacing(20)
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addStretch(1)
            if secondary:
                b2 = button(secondary[0])
                b2.clicked.connect(secondary[1])
                row.addWidget(b2)
                self.buttons.append(b2)
            if action:
                b = button(action[0], action_icon, "primary")
                b.clicked.connect(action[1])
                row.addWidget(b)
                self.buttons.insert(0, b)
            row.addStretch(1)
            lay.addLayout(row)
        lay.addStretch(1)
