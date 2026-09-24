from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QPainter, QPainterPath
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .. import icons, theme
from .base import label
from .charts import Sparkline


class _IconTile(QWidget):
    def __init__(self, name: str, role: str, parent=None) -> None:
        super().__init__(parent)
        self._name, self._role = name, role
        self.setFixedSize(28, 28)
        theme.on_change(lambda *_: self.update(), self)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 7, 7)
        p.fillPath(path, theme.c(theme.soft_role(self._role)))
        pm = icons.pixmap(self._name, theme.fg_role(self._role), 15)
        p.drawPixmap(int((self.width() - 15) / 2), int((self.height() - 15) / 2), pm)
        p.end()


class DeltaChip(QLabel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(18)
        self._val: float | None = None
        self._suffix = ""
        theme.on_change(lambda *_: self._paint(), self)

    def set_delta(self, value: float | None, suffix: str = "vs last week") -> None:
        self._val, self._suffix = value, suffix
        self._paint()

    def _paint(self) -> None:
        v = self._val
        if v is None:
            self.setText("")
            self.hide()
            return
        self.show()
        role = "success" if v > 0 else "danger" if v < 0 else "text_faint"
        arrow = "↑" if v > 0 else "↓" if v < 0 else ""
        num = f"{abs(v):.0f}%" if abs(v) >= 1 or v == 0 else f"{abs(v):.1f}%"
        col = theme.hex_(role)
        faint = theme.hex_("text_faint")
        self.setText(f'<span style="color:{col}; font-weight:600">{arrow}{num}</span>'
                     f'<span style="color:{faint}">&nbsp;&nbsp;{self._suffix}</span>')
        self.setStyleSheet("font-size: 12px;")


class StatCard(QFrame):
    """KPI tile: icon + title, big metric, delta vs previous period, sparkline."""

    def __init__(self, title: str, icon: str, role: str = "accent", parent=None) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(_IconTile(icon, role))
        self.title = label(title, "small")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.title, 1)
        lay.addLayout(top)
        mid = QHBoxLayout()
        mid.setSpacing(8)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.value = label("0", "metric")
        self.value.setFont(theme.tabular(theme.font("display")))
        col.addWidget(self.value)
        self.delta = DeltaChip()
        col.addWidget(self.delta)
        mid.addLayout(col, 1)
        self.spark = Sparkline(role=role)
        mid.addWidget(self.spark, 0, Qt.AlignmentFlag.AlignBottom)
        lay.addLayout(mid)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(240, 124)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(150, 124)

    def resizeEvent(self, e) -> None:  # noqa: N802
        # the sparkline is decoration: drop it before the numbers get cramped
        self._fit()
        super().resizeEvent(e)

    def _fit(self) -> None:
        has_series = bool(getattr(self, "_has_series", False))
        self.spark.setVisible(has_series and self.width() >= 250)

    def set(self, value: int | str, delta: float | None = None, series: list[float] | None = None,
            delta_suffix: str = "vs last week") -> None:
        self.value.setText(f"{value:,}" if isinstance(value, int) else str(value))
        self.delta.set_delta(delta, delta_suffix)
        if series is not None:
            self.spark.set_values(series)
            self._has_series = len(series) > 1 and any(series)
            self._fit()
