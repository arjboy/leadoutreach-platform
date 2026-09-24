"""Hand-painted charts (QPainter, no matplotlib): Sparkline, AreaChart, FunnelChart, BarList."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from .. import theme


def _nice_max(v: float, ticks: int = 4) -> float:
    """Smallest 'round' axis maximum >= v whose tick step is a nice number."""
    if v <= 0:
        return ticks
    raw = v / ticks
    exp = 10 ** math.floor(math.log10(raw))
    for m in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if raw <= m * exp:
            step = m * exp
            break
    if step < 1:
        step = 1
    return step * ticks


def _fmt(n: float) -> str:
    n = float(n)
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if abs(n) >= 10_000:
        return f"{n / 1000:.0f}k"
    if abs(n) >= 1000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return f"{int(n)}" if n == int(n) else f"{n:.1f}"


def _smooth_path(pts: list[QPointF]) -> QPainterPath:
    path = QPainterPath(pts[0])
    if len(pts) < 3:
        for p in pts[1:]:
            path.lineTo(p)
        return path
    for i in range(1, len(pts)):
        p0, p1 = pts[i - 1], pts[i]
        dx = (p1.x() - p0.x()) / 2.2
        path.cubicTo(QPointF(p0.x() + dx, p0.y()), QPointF(p1.x() - dx, p1.y()), p1)
    return path


class Sparkline(QWidget):
    def __init__(self, values: list[float] | None = None, role: str = "accent", parent=None) -> None:
        super().__init__(parent)
        self._v = list(values or [])
        self._role = role
        self.setMinimumSize(72, 28)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        theme.on_change(lambda *_: self.update(), self)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(88, 32)

    def set_values(self, values: list[float], role: str | None = None) -> None:
        self._v = list(values)
        if role:
            self._role = role
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        if len(self._v) < 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 3, -2, -3)
        lo, hi = min(self._v), max(self._v)
        span = (hi - lo) or 1
        n = len(self._v)
        pts = [QPointF(r.left() + r.width() * i / (n - 1), r.bottom() - (v - lo) / span * r.height())
               for i, v in enumerate(self._v)]
        line = _smooth_path(pts)
        area = QPainterPath(line)
        area.lineTo(r.right(), r.bottom() + 3)
        area.lineTo(r.left(), r.bottom() + 3)
        area.closeSubpath()
        g = QLinearGradient(0, r.top(), 0, r.bottom())
        g.setColorAt(0, theme.c(self._role, 0.28))
        g.setColorAt(1, theme.c(self._role, 0.0))
        p.fillPath(area, g)
        pen = QPen(theme.c(self._role), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawPath(line)
        p.setBrush(theme.c(self._role))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(pts[-1], 2.4, 2.4)
        p.end()


class AreaChart(QWidget):
    """Single-series area chart with y gridlines, sparse x labels and hover readout."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pts: list[tuple[str, float]] = []
        self._hover: int | None = None
        self.setMouseTracking(True)
        self.setMinimumHeight(200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        theme.on_change(lambda *_: self.update(), self)

    def set_data(self, points: list[tuple[str, float]]) -> None:
        self._pts = list(points)
        self._hover = None
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(36, 10, -8, -26)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if not self._pts:
            return
        r = self._plot_rect()
        n = len(self._pts)
        i = round((e.position().x() - r.left()) / max(1, r.width()) * (n - 1)) if n > 1 else 0
        i = max(0, min(n - 1, i))
        if i != self._hover:
            self._hover = i
            self.update()
            lbl, v = self._pts[i]
            QToolTip.showText(e.globalPosition().toPoint(), f"{lbl}\n{int(v):,} leads", self)

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = None
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self._plot_rect()
        vals = [v for _, v in self._pts] or [0]
        top = _nice_max(max(vals))
        f = theme.font("caption")
        p.setFont(f)
        fm = QFontMetrics(f)
        # gridlines + y labels
        for k in range(5):
            y = r.bottom() - r.height() * k / 4
            p.setPen(QPen(theme.c("chart_grid"), 1, Qt.PenStyle.SolidLine if k == 0 else Qt.PenStyle.DashLine))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(theme.c("text_faint"))
            p.drawText(QRectF(0, y - 8, r.left() - 8, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       _fmt(top * k / 4))
        n = len(self._pts)
        if n == 0:
            p.end()
            return
        xs = [r.left() + (r.width() * i / (n - 1) if n > 1 else r.width() / 2) for i in range(n)]
        pts = [QPointF(xs[i], r.bottom() - (v / top) * r.height()) for i, (_, v) in enumerate(self._pts)]
        # x labels: first, middle, last (+ quarters when wide)
        idxs = sorted({0, n - 1, n // 2} | ({n // 4, 3 * n // 4} if r.width() > 520 else set()))
        p.setPen(theme.c("text_faint"))
        for i in idxs:
            t = self._pts[i][0]
            w = fm.horizontalAdvance(t)
            x = min(max(xs[i] - w / 2, r.left()), r.right() - w)
            p.drawText(QPointF(x, r.bottom() + 18), t)
        line = _smooth_path(pts) if n > 1 else QPainterPath(pts[0])
        if n > 1:
            area = QPainterPath(line)
            area.lineTo(xs[-1], r.bottom())
            area.lineTo(xs[0], r.bottom())
            area.closeSubpath()
            g = QLinearGradient(0, r.top(), 0, r.bottom())
            g.setColorAt(0, theme.c("accent", 0.30))
            g.setColorAt(1, theme.c("accent", 0.0))
            p.fillPath(area, g)
        pen = QPen(theme.c("accent"), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)
        if self._hover is not None:
            hp = pts[self._hover]
            p.setPen(QPen(theme.c("border_strong"), 1))
            p.drawLine(QPointF(hp.x(), r.top()), QPointF(hp.x(), r.bottom()))
            p.setBrush(theme.c("surface"))
            p.setPen(QPen(theme.c("accent"), 2))
            p.drawEllipse(hp, 4.5, 4.5)
        p.end()


class FunnelChart(QWidget):
    """Horizontal stage bars; each stage in its semantic colour with share of total."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[tuple[str, int, str]] = []
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        theme.on_change(lambda *_: self.update(), self)

    def set_data(self, rows: list[tuple[str, int, str]]) -> None:
        """rows = [(label, count, role)]"""
        self._rows = list(rows)
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        if not self._rows:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        total = sum(c for _, c, _ in self._rows) or 1
        mx = max(c for _, c, _ in self._rows) or 1
        n = len(self._rows)
        row_h = min(40.0, self.height() / n)
        label_w = 84
        num_w = 92
        bar_x = label_w
        bar_w = max(10.0, self.width() - label_w - num_w)
        fb = theme.font("body")
        fs = theme.font("small")
        for i, (name, cnt, role) in enumerate(self._rows):
            y = i * row_h
            cy = y + row_h / 2
            p.setFont(fb)
            p.setPen(theme.c("text_muted"))
            p.drawText(QRectF(0, y, label_w - 8, row_h), Qt.AlignmentFlag.AlignVCenter, name)
            track = QRectF(bar_x, cy - 7, bar_w, 14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.c("surface_alt"))
            p.drawRoundedRect(track, 4, 4)
            w = bar_w * (cnt / mx)
            if cnt > 0:
                p.setBrush(theme.c(role))
                p.drawRoundedRect(QRectF(bar_x, cy - 7, max(4.0, w), 14), 4, 4)
            p.setFont(fb)
            p.setPen(theme.c("text"))
            num = f"{cnt:,}"
            p.drawText(QRectF(bar_x + bar_w + 8, y, 46, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       num)
            p.setFont(fs)
            p.setPen(theme.c("text_faint"))
            p.drawText(QRectF(bar_x + bar_w + 56, y, num_w - 56, row_h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{cnt * 100 / total:.0f}%")
        p.end()


class BarList(QWidget):
    """Ranked list with proportional background bars (label inside the bar, value on the right)."""

    def __init__(self, parent=None, role: str = "accent") -> None:
        super().__init__(parent)
        self._rows: list[tuple[str, int]] = []
        self._role = role
        self._row_h = 30
        self._gap = 6
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        theme.on_change(lambda *_: self.update(), self)

    def set_data(self, rows: list[tuple[str, int]]) -> None:
        self._rows = list(rows)
        self.setMinimumHeight(max(1, len(self._rows)) * (self._row_h + self._gap))
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(300, max(1, len(self._rows)) * (self._row_h + self._gap))

    def paintEvent(self, _e) -> None:  # noqa: N802
        if not self._rows:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mx = max(v for _, v in self._rows) or 1
        num_w = 56
        full = self.width() - num_w
        fb = theme.font("body")
        p.setFont(fb)
        fm = QFontMetrics(fb)
        for i, (name, v) in enumerate(self._rows):
            y = i * (self._row_h + self._gap)
            w = max(6.0, full * v / mx)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.c(theme.soft_role(self._role)) if i == 0 else theme.c("pressed"))
            p.drawRoundedRect(QRectF(0, y, w, self._row_h), 6, 6)
            p.setPen(theme.c("text"))
            p.drawText(QRectF(10, y, full - 16, self._row_h), Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(name, Qt.TextElideMode.ElideRight, int(full - 20)))
            p.setPen(theme.c("text_muted"))
            p.drawText(QRectF(full, y, num_w, self._row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       f"{v:,}")
        p.end()
