"""iOS-style on/off switch with its label painted beside it (a QCheckBox underneath, so isChecked/toggled work)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QCheckBox

from .. import theme


class Switch(QCheckBox):
    TRACK_W, TRACK_H = 38, 22

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        theme.on_change(lambda *_: self.update(), self)

    def sizeHint(self) -> QSize:  # noqa: N802
        tw = self.fontMetrics().horizontalAdvance(self.text()) + 28 if self.text() else 0
        return QSize(self.TRACK_W + tw + 4, max(self.TRACK_H, self.fontMetrics().height()) + 6)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        track = QRectF(2, (h - self.TRACK_H) / 2, self.TRACK_W, self.TRACK_H)
        on = self.isChecked()
        p.setPen(Qt.PenStyle.NoPen)
        if self.hasFocus():
            p.setPen(theme.c("focus"))
        p.setBrush(theme.c("accent") if on else theme.c("border_strong"))
        p.drawRoundedRect(track, self.TRACK_H / 2, self.TRACK_H / 2)
        d = self.TRACK_H - 6
        x = track.right() - d - 3 if on else track.left() + 3
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c("on_accent") if on else theme.c("surface"))
        p.drawEllipse(QRectF(x, track.top() + 3, d, d))
        if self.text():
            p.setPen(theme.c("text"))
            p.setFont(self.font())
            p.drawText(QRectF(self.TRACK_W + 12, 0, self.width() - self.TRACK_W - 12, h),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self.text())
        p.end()
