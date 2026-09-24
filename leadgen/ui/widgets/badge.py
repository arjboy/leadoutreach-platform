"""Score badges, pipeline/status pills and tag chips - as widgets and as paint helpers
so table delegates draw exactly the same thing."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import theme

SCORE_LABEL = {"High": "High", "Medium": "Medium", "Low": "Low"}


def role_for(kind: str, value: str) -> str:
    if kind == "score":
        return theme.SCORE_ROLE.get(value, "neutral")
    if kind == "pipeline":
        return theme.PIPELINE_ROLE.get(value, "neutral")
    if kind == "status":
        return theme.STATUS_ROLE.get(value, "neutral")
    return "neutral"


_cap: dict[str, object] = {}


def _caption():
    if "f" not in _cap:
        _cap["f"] = theme.font("caption")
        _cap["fm"] = QFontMetrics(_cap["f"])
    return _cap["f"]


def pill_width(text: str, dot: bool = True, font=None) -> int:
    fm = QFontMetrics(font) if font is not None and font is not _cap.get("f") else (_caption(), _cap["fm"])[1]
    return fm.horizontalAdvance(text) + (22 if dot else 14)


def paint_pill(p: QPainter, x: float, cy: float, text: str, role: str, dot: bool = True,
               height: int = 20) -> float:
    """Paint a soft pill with optional leading dot, left-aligned at x and vertically centred on cy.
    Returns the painted width."""
    f = _caption()
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setFont(f)
    w = pill_width(text, dot, f)
    r = QRectF(x, cy - height / 2, w, height)
    path = QPainterPath()
    path.addRoundedRect(r, height / 2, height / 2)
    p.fillPath(path, theme.c(theme.soft_role(role)))
    tx = r.x() + 7
    if dot:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c(role))
        p.drawEllipse(QRectF(r.x() + 8, cy - 3, 6, 6))
        tx = r.x() + 18
    p.setPen(theme.c(theme.fg_role(role)))
    p.drawText(QRectF(tx, r.y(), w, height), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
    p.restore()
    return w


def paint_tag(p: QPainter, x: float, cy: float, text: str, max_right: float, height: int = 20) -> float:
    """Neutral outlined tag chip. Returns width (0 if it did not fit)."""
    f = _caption()
    fm = _cap["fm"]
    w = fm.horizontalAdvance(text) + 14
    if x + w > max_right:
        return 0
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setFont(f)
    r = QRectF(x + 0.5, cy - height / 2 + 0.5, w - 1, height - 1)
    p.setPen(theme.c("border_strong"))
    p.setBrush(theme.c("surface_alt"))
    p.drawRoundedRect(r, 6, 6)
    p.setPen(theme.c("text_muted"))
    p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
    p.restore()
    return w


class Badge(QWidget):
    """Pill widget: Badge("High", kind="score") / Badge("Won", kind="pipeline") / Badge("3 new", role="success")."""

    def __init__(self, text: str = "", kind: str | None = None, role: str | None = None, dot: bool = True,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text, self._kind, self._role, self._dot = text, kind, role, dot
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        theme.on_change(lambda *_: self.update(), self)

    def set(self, text: str, kind: str | None = None, role: str | None = None) -> None:
        self._text = text
        if kind is not None:
            self._kind = kind
        if role is not None:
            self._role = role
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._text

    def role(self) -> str:
        return self._role or (role_for(self._kind, self._text) if self._kind else "neutral")

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(pill_width(self._text, self._dot), 22)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        paint_pill(p, 0, self.height() / 2, self._text, self.role(), self._dot)
        p.end()
