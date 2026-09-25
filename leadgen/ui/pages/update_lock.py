"""Blocking 'this version is no longer supported' page (same look as the activation lockout). No app pages exist
behind it: the caller hides the main window and shows only this."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ... import branding
from .. import announcements as ann_mod
from .. import icons, theme
from ..widgets.base import button, label, set_prop
from ..widgets.sidebar import Wordmark

REASON = "This version is no longer supported — please update"


class UpdateLockPage(QWidget):
    quitRequested = Signal()

    def __init__(self, info=None) -> None:
        super().__init__()
        self.info = info
        self.setObjectName("UpdateLockPage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)
        self.card = QFrame()
        self.card.setMaximumWidth(520)
        self.card.setProperty("card", True)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(32, 32, 32, 32)
        lay.setSpacing(12)
        brand = QHBoxLayout()
        brand.setContentsMargins(0, 0, 0, 4)
        brand.addWidget(Wordmark(34))
        brand.addStretch(1)
        lay.addLayout(brand)
        self.banner = QFrame()
        set_prop(self.banner, "notice", "danger")
        bn = QHBoxLayout(self.banner)
        bn.setContentsMargins(14, 10, 12, 10)
        bn.setSpacing(10)
        self.banner_icon = label("")
        self.banner_icon.setFixedSize(18, 18)
        bn.addWidget(self.banner_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.banner_text = label(REASON, "h3", wrap=True)
        bn.addWidget(self.banner_text, 1)
        lay.addWidget(self.banner)
        lay.addSpacing(6)
        self.heading = label("Update required", "display", wrap=True)
        lay.addWidget(self.heading)
        latest = f" ({info.version})" if info is not None and getattr(info, "version", "") else ""
        self.subtitle = label(f"A newer version of {branding.APP_NAME}{latest} is needed to keep going. Your leads "
                              "and data stay on this computer and are untouched by the update.", "muted", wrap=True)
        lay.addWidget(self.subtitle)
        lay.addSpacing(8)
        url = ann_mod.web_url(getattr(info, "download_url", "")) if info is not None else None
        self.download_btn = button("Download the update", "external", "primary", "lg")
        self.download_btn.setMinimumHeight(44)
        self.download_btn.clicked.connect(lambda: ann_mod.open_url(url))
        self.download_btn.setVisible(bool(url))
        lay.addWidget(self.download_btn)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 4, 0, 0)
        self.support = label("Need help? Contact support.", "faint", wrap=True)
        foot.addWidget(self.support, 1)
        self.quit_btn = button("Quit", None, "link", "sm")
        self.quit_btn.setAccessibleName(f"Quit {branding.APP_NAME}")
        self.quit_btn.clicked.connect(self.quitRequested.emit)
        foot.addWidget(self.quit_btn, 0, Qt.AlignmentFlag.AlignRight)
        lay.addLayout(foot)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.card, 100)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)
        theme.on_change(lambda *_: self._paint(), self)
        self._paint()

    def _paint(self) -> None:
        self.banner_icon.setPixmap(icons.pixmap("alert", "danger", 18))

    def keyPressEvent(self, e) -> None:  # noqa: N802 - Esc must never dismiss the lockout
        if e.key() == Qt.Key.Key_Escape:
            e.accept()
            return
        super().keyPressEvent(e)
