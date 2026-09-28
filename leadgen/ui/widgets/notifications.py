"""Top-bar notification bell with an unread badge, the Notifications popover, and the slim update banner."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .. import announcements as ann_mod
from .. import icons, theme
from .base import apply_shadow, button, label, set_prop

PANEL_W = 400
PANEL_MAX_H = 460


class Badge(QLabel):
    """Small count pill drawn over the bell."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._n = 0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFixedHeight(16)
        self.hide()
        theme.on_change(lambda *_: self.update(), self)

    def set_count(self, n: int) -> None:
        self._n = n
        self.setVisible(n > 0)
        txt = "9+" if n > 9 else str(n)
        self.setText(txt)
        self.setFixedWidth(16 if len(txt) == 1 else 22)
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        if not self._n:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(theme.c("surface"))
        p.setBrush(theme.c("danger"))
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        f = theme.font("caption")
        f.setWeight(f.Weight.Bold)
        f.setPixelSize(10)
        p.setFont(f)
        p.setPen(Qt.GlobalColor.white)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())
        p.end()


class AnnouncementRow(QFrame):
    def __init__(self, center, a: dict) -> None:
        super().__init__()
        self.center, self.ann = center, a
        self.unread = not center.is_read(a["id"])
        self.setProperty("annrow", True)
        self.setObjectName("AnnRow")
        level = a.get("level") if a.get("level") in ann_mod.LEVELS else "info"
        role = ann_mod.LEVEL_ROLE[level]
        self.level = level
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 6, 10)
        lay.setSpacing(10)
        ic = QLabel()
        ic.setFixedSize(30, 30)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setPixmap(icons.pixmap({"info": "info", "warning": "alert", "critical": "x-circle"}[level], role, 16))
        ic.setStyleSheet(f"background: {theme.hex_(theme.soft_role(role))}; border-radius: 9px;")
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.title = label(str(a.get("title") or ""), None, wrap=True)
        self.title.setStyleSheet("font-weight: 600;" if self.unread else "font-weight: 500;")
        head.addWidget(self.title, 1)
        self.dot = QLabel()
        self.dot.setFixedSize(8, 8)
        self.dot.setStyleSheet(f"background: {theme.hex_('accent')}; border-radius: 4px;")
        self.dot.setVisible(False)            # never show an unparented widget: it would flash up as a window
        head.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(head)
        self.body = label(str(a.get("body") or ""), "muted", wrap=True)
        col.addWidget(self.body)
        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.when = label(ann_mod.ago(center.when(a)), "faint")
        foot.addWidget(self.when)
        self.link_btn = None
        url = ann_mod.web_url(a.get("url"))
        if url:
            self.link_btn = button("Learn more", "external", "link", "sm")
            self.link_btn.clicked.connect(lambda: self._open(url))
            foot.addWidget(self.link_btn)
        foot.addStretch(1)
        col.addLayout(foot)
        lay.addLayout(col, 1)
        self.dismiss_btn = button("", "x", "ghost", "sm", tooltip="Dismiss", icon_role="text_faint")
        self.dismiss_btn.clicked.connect(lambda: center.dismiss(a["id"]))
        lay.addWidget(self.dismiss_btn, 0, Qt.AlignmentFlag.AlignTop)
        self.dot.setVisible(self.unread)

    def _open(self, url: str) -> None:
        self.center.mark_read(self.ann["id"])
        ann_mod.open_url(url)


class NotificationsPanel(QFrame):
    """Popover under the bell: announcement cards, dismiss per item, Mark all read, 'You're up to date'."""

    def __init__(self, center, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.center = center
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAccessibleName("Notifications")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 6, 14, 22)
        self.card = QFrame()
        self.card.setObjectName("Overlay")
        self.card.setFixedWidth(PANEL_W)
        apply_shadow(self.card, "lg")
        outer.addWidget(self.card)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(16, 12, 10, 10)
        head.setSpacing(8)
        head.addWidget(label("Notifications", "h3"))
        self.loading = label("Checking…", "faint")
        self.loading.hide()
        head.addWidget(self.loading)
        head.addStretch(1)
        self.mark_all = button("Mark all read", None, "link", "sm")
        self.mark_all.clicked.connect(center.mark_all_read)
        head.addWidget(self.mark_all)
        lay.addLayout(head)
        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background: {theme.hex_('border')};")
        lay.addWidget(sep)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setStyleSheet("background: transparent;")
        self.host = QWidget()
        self.host.setStyleSheet("background: transparent;")
        self.rows_lay = QVBoxLayout(self.host)
        self.rows_lay.setContentsMargins(6, 6, 6, 6)
        self.rows_lay.setSpacing(4)
        self.scroll.setWidget(self.host)
        lay.addWidget(self.scroll)
        self.empty = QWidget()
        el = QVBoxLayout(self.empty)
        el.setContentsMargins(24, 30, 24, 34)
        el.setSpacing(8)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_icon)
        t = label("You're up to date", "h3")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(t)
        s = label("New announcements from LeadOutreach will show up here.", "muted", wrap=True)
        s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(s)
        lay.addWidget(self.empty)
        self.rows: list[AnnouncementRow] = []
        center.changed.connect(self.rebuild)
        center.loadingChanged.connect(self._on_loading)
        theme.on_change(lambda *_: self.rebuild(), self)
        self.rebuild()

    def _on_loading(self, on: bool) -> None:
        self.loading.setVisible(on)

    def rebuild(self) -> None:
        while self.rows_lay.count():                      # rows and the trailing stretch
            it = self.rows_lay.takeAt(0)
            if it.widget() is not None:
                it.widget().hide()
                it.widget().setParent(None)
                it.widget().deleteLater()
        self.rows = []
        items = list(self.center.items)
        for a in items:
            r = AnnouncementRow(self.center, a)
            self.rows.append(r)
            self.rows_lay.addWidget(r)
        self.rows_lay.addStretch(1)
        self.empty_icon.setPixmap(icons.pixmap("check-circle", "success", 30))
        self.empty.setVisible(not items)
        self.scroll.setVisible(bool(items))
        self.mark_all.setEnabled(self.center.unread_count > 0)
        self.loading.setVisible(self.center.busy)
        self.mark_all.setVisible(bool(items))
        self._fit()
        QTimer.singleShot(0, self._fit)          # again once the new rows are polished (word-wrapped heights)

    def _fit(self) -> None:
        if self.rows:
            for r in self.rows:
                r.ensurePolished()
            h = self.rows_lay.heightForWidth(PANEL_W - 4)
            if h <= 0:
                h = self.host.sizeHint().height()
            self.scroll.setFixedHeight(max(96, min(PANEL_MAX_H, h + 2)))
        self.layout().activate()
        self.adjustSize()

    def show_below(self, anchor: QWidget) -> None:
        self.rebuild()
        g = anchor.mapToGlobal(QPoint(anchor.width(), anchor.height()))
        self.move(g.x() - self.width() + 14, g.y() - 2)
        self.show()
        self.raise_()
        self._fit()


class NotificationBell(QPushButton):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setProperty("variant", "ghost")
        self.setProperty("icononly", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Notifications")
        self.setAccessibleName("Notifications")
        icons.bind(self, "bell", "text_muted", 16, active="text")
        self.badge = Badge(self)
        self.center = None
        self.panel: NotificationsPanel | None = None
        self.clicked.connect(self.open_panel)
        self.hide()

    def attach(self, center) -> None:
        self.center = center
        center.changed.connect(self._sync)
        self.setVisible(center.enabled)
        self._sync()

    def _sync(self) -> None:
        n = self.center.unread_count if self.center else 0
        self.badge.set_count(n)
        self.badge.move(self.width() - self.badge.width() - 1, 2)
        self.setToolTip(f"Notifications ({n} unread)" if n else "Notifications")

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        if self.center:
            self._sync()

    def open_panel(self) -> NotificationsPanel | None:
        if self.center is None:
            return None
        if self.panel is None:
            self.panel = NotificationsPanel(self.center, self.window())
        if self.panel.isVisible():
            self.panel.hide()
            return self.panel
        self.center.refresh_async()          # worker thread; the panel updates itself when it finishes
        self.panel.show_below(self)
        return self.panel


class UpdateBanner(QFrame):
    """'LeadOutreach X.Y is available - What's new / Download', dismissible per version. While a required update is
    counting down to `enforce_after` it instead reads 'LeadOutreach X.Y is required from <date> - update now', has no
    dismiss button, and its own countdown text refreshes every 30 s without waiting for a server push."""

    def __init__(self, center, app_name: str) -> None:
        super().__init__()
        self.center, self.app_name = center, app_name
        self.setProperty("notice", "info")
        self.setFixedHeight(40)
        self._info = None
        self._tick = QTimer(self)
        self._tick.setInterval(30_000)
        self._tick.timeout.connect(self._retext)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 0, 12, 0)
        outer.setSpacing(0)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        row.addWidget(self.icon)
        self.text = label("", None)
        self.text.setStyleSheet("font-weight: 500;")
        row.addWidget(self.text)
        self.notes_btn = button("What's new", None, "link", "sm")
        self.notes_btn.clicked.connect(self._show_notes)
        row.addWidget(self.notes_btn)
        row.addStretch(1)
        self.download_btn = button("Download", "external", "link", "sm")
        self.download_btn.clicked.connect(lambda: ann_mod.open_url(self._info.download_url if self._info else None))
        row.addWidget(self.download_btn)
        self.close_btn = button("", "x", "ghost", "sm", tooltip="Dismiss", icon_role="text_muted")
        self.close_btn.clicked.connect(center.dismiss_update)
        row.addWidget(self.close_btn)
        outer.addLayout(row)
        self.notes_box = None
        center.updateChanged.connect(self.sync)
        theme.on_change(lambda *_: self._paint_icon(), self)
        self._paint_icon()
        self.sync()

    def _paint_icon(self) -> None:
        counting_down = getattr(self._info, "state", "available") == "countdown"
        self.icon.setPixmap(icons.pixmap("clock" if counting_down else "info",
                                         "warning" if counting_down else "info", 16))

    def _show_notes(self) -> None:
        from .dialogs import StyledDialog
        info = self._info
        if info is None:
            return
        dlg = StyledDialog(self.window(), f"What's new in {self.app_name} {info.version}",
                           (info.notes or "").strip()[:2000], icon="info", role="info")
        dlg.lay.addLayout(_close_row(dlg))
        dlg.exec()

    def sync(self) -> None:
        info = self.center.update_banner_info()
        self._info = info
        if info is None:
            self._tick.stop()
            self.hide()
            return
        counting_down = getattr(info, "state", "available") == "countdown"
        self.setProperty("notice", "warning" if counting_down else "info")
        self._paint_icon()
        self._retext()
        self.notes_btn.setVisible(bool((info.notes or "").strip()))
        self.download_btn.setVisible(bool(ann_mod.web_url(info.download_url)))
        self.close_btn.setVisible(not counting_down)
        if counting_down and not self._tick.isActive():
            self._tick.start()
        elif not counting_down:
            self._tick.stop()
        self.style().unpolish(self)
        self.style().polish(self)
        self.show()

    def _retext(self) -> None:
        info = self._info
        if info is None:
            return
        if getattr(info, "state", "available") == "countdown" and info.seconds_left is not None:
            when = ""
            if getattr(info, "enforce_after", None):
                import time as _t
                when = " from " + _t.strftime("%d %b", _t.localtime(info.enforce_after))
            self.text.setText(f"{self.app_name} {info.version} is required{when} — update now "
                              f"({ann_mod.countdown_text(info.seconds_left)} left)")
        else:
            self.text.setText(f"{self.app_name} {info.version} is available")
            if self._tick.isActive():
                self._tick.stop()


def _close_row(dlg) -> QHBoxLayout:
    row = QHBoxLayout()
    row.addStretch(1)
    b = button("Close", None, "primary")
    b.clicked.connect(dlg.accept)
    row.addWidget(b)
    return row
