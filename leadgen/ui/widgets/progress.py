"""ProgressRing and Skeleton loaders."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import theme


class ProgressRing(QWidget):
    """Circular progress. value in [0,1]; value None = indeterminate spinner."""

    def __init__(self, size: int = 132, thickness: int = 10, parent=None) -> None:
        super().__init__(parent)
        self._value: float | None = 0.0
        self._shown = 0.0
        self._thick = thickness
        self._caption = ""
        self._angle = 0
        self._role = "accent"
        self.setFixedSize(size, size)
        self._spin = QTimer(self)
        self._spin.setInterval(16)
        self._spin.timeout.connect(self._tick)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(350)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        theme.on_change(lambda *_: self.update(), self)

    def _on_anim(self, v) -> None:
        self._shown = float(v)
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle + 6) % 360
        self.update()

    def set_value(self, value: float | None, caption: str | None = None, animate: bool = True) -> None:
        if caption is not None:
            self._caption = caption
        self._value = value
        if value is None:
            if not self._spin.isActive():
                self._spin.start()
        else:
            self._spin.stop()
            value = max(0.0, min(1.0, value))
            if animate and self.isVisible():
                self._anim.stop()
                self._anim.setStartValue(self._shown)
                self._anim.setEndValue(value)
                self._anim.start()
            else:
                self._shown = value
        self.update()

    def set_role(self, role: str) -> None:
        self._role = role
        self.update()

    def value(self) -> float | None:
        return self._value

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._thick
        r = QRectF(self.rect()).adjusted(t / 2 + 1, t / 2 + 1, -t / 2 - 1, -t / 2 - 1)
        pen = QPen(theme.c("surface_alt"), t)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawEllipse(r)
        pen.setColor(theme.c(self._role))
        p.setPen(pen)
        if self._value is None:
            p.drawArc(r, int((90 - self._angle) * 16), int(-100 * 16))
            text = "…"
        else:
            if self._shown > 0.001:
                p.drawArc(r, 90 * 16, int(-self._shown * 360 * 16))
            text = f"{self._shown * 100:.0f}%"
        f = theme.tabular(theme.font("display"))
        f.setPixelSize(max(14, int(self.width() * 0.2)))
        p.setFont(f)
        p.setPen(theme.c("text"))
        body = QRectF(self.rect())
        if self._caption:
            p.drawText(body.adjusted(0, -12, 0, -12), Qt.AlignmentFlag.AlignCenter, text)
            p.setFont(theme.font("small"))
            p.setPen(theme.c("text_muted"))
            p.drawText(body.adjusted(t + 8, 22, -t - 8, 22), Qt.AlignmentFlag.AlignCenter, self._caption)
        else:
            p.drawText(body, Qt.AlignmentFlag.AlignCenter, text)
        p.end()


class Skeleton(QWidget):
    """Shimmering placeholder. ``lines`` is a list of relative widths (0..1) per bar."""

    def __init__(self, lines: list[float] | None = None, bar_height: int = 12, gap: int = 12,
                 radius: int = 6, parent=None) -> None:
        super().__init__(parent)
        self._lines = lines or [0.9, 0.7, 0.8]
        self._bh, self._gap, self._rad = bar_height, gap, radius
        self._phase = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(1300)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._set_phase)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme.on_change(lambda *_: self.update(), self)

    def _set_phase(self, v) -> None:
        self._phase = float(v)
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        n = len(self._lines)
        return QSize(200, n * self._bh + (n - 1) * self._gap)

    def showEvent(self, e) -> None:  # noqa: N802
        self._anim.start()
        super().showEvent(e)

    def hideEvent(self, e) -> None:  # noqa: N802
        self._anim.stop()
        super().hideEvent(e)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        x0 = -w + self._phase * 2 * w
        g = QLinearGradient(x0, 0, x0 + w, 0)
        g.setColorAt(0.0, theme.c("skeleton"))
        g.setColorAt(0.5, theme.c("skeleton_hi"))
        g.setColorAt(1.0, theme.c("skeleton"))
        y = 0
        for frac in self._lines:
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, y, w * frac, self._bh), self._rad, self._rad)
            p.fillPath(path, g)
            y += self._bh + self._gap
        p.end()
