"""Top bar: breadcrumb, global search, command palette button, theme toggle, user chip."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QWidget

from .. import icons, theme
from .base import button, label, popup_menu


def initials(name: str) -> str:
    parts = [p for p in name.split() if p[:1].isalnum()]
    if not parts:
        return "?"
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


class Avatar(QWidget):
    def __init__(self, name: str = "", size: int = 26, parent=None) -> None:
        super().__init__(parent)
        self._name = name
        self.setFixedSize(size, size)
        theme.on_change(lambda *_: self.update(), self)

    def set_name(self, name: str) -> None:
        self._name = name
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c("accent_soft"))
        p.drawEllipse(QRectF(self.rect()))
        f = theme.font("caption")
        f.setWeight(f.Weight.DemiBold)
        p.setFont(f)
        p.setPen(theme.c("accent_text"))
        p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, initials(self._name))
        p.end()


class SearchField(QLineEdit):
    """Line edit with a leading search icon and trailing shortcut hint."""

    def __init__(self, placeholder: str = "Search", hint: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setProperty("search", True)
        self.setPlaceholderText(placeholder)
        self._hint = hint
        theme.on_change(lambda *_: self.update(), self)

    def paintEvent(self, e) -> None:  # noqa: N802
        super().paintEvent(e)
        p = QPainter(self)
        p.drawPixmap(11, (self.height() - 15) // 2, icons.pixmap("search", "text_faint", 15))
        if self._hint and not self.text() and not self.hasFocus():
            f = theme.font("caption")
            p.setFont(f)
            w = p.fontMetrics().horizontalAdvance(self._hint) + 12
            r = QRectF(self.width() - w - 8, (self.height() - 20) / 2, w, 20)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(theme.c("border"))
            p.setBrush(theme.c("surface_alt"))
            p.drawRoundedRect(r, 5, 5)
            p.setPen(theme.c("text_faint"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self._hint)
        p.end()


class TopBar(QWidget):
    searchSubmitted = Signal(str)
    themeRequested = Signal(str)       # system | dark | light
    paletteRequested = Signal()
    settingsRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("TopBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(56)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(24, 0, 0, 0)
        lay.setSpacing(8)
        from .project import ProjectSwitcher

        self.crumb_root = ProjectSwitcher()   # "Restaurants > Leads": the project is the workspace
        sep = QLabel()
        sep.setPixmap(icons.pixmap("chevron-right", "text_faint", 14))
        theme.on_change(lambda *_: sep.setPixmap(icons.pixmap("chevron-right", "text_faint", 14)), sep)
        self.crumb = label("Dashboard", None)
        self.crumb.setStyleSheet("font-weight: 600;")
        lay.addWidget(self.crumb_root)
        lay.addWidget(sep)
        lay.addWidget(self.crumb)
        lay.addStretch(1)
        self.search = SearchField("Search leads by name, phone, city…", "Ctrl F")
        self.search.setFixedWidth(340)
        self.search.returnPressed.connect(lambda: self.searchSubmitted.emit(self.search.text().strip()))
        lay.addWidget(self.search)
        lay.addSpacing(4)
        self.palette_btn = button("", "command", "ghost", tooltip="Command palette (Ctrl+K)")
        self.palette_btn.clicked.connect(self.paletteRequested.emit)
        lay.addWidget(self.palette_btn)
        from .notifications import NotificationBell

        self.bell = NotificationBell()          # hidden until announcements are attached (release channel)
        lay.addWidget(self.bell)
        self.theme_btn = QPushButton()
        self.theme_btn.setProperty("variant", "ghost")
        self.theme_btn.setProperty("icononly", True)
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.setToolTip("Theme")
        menu = QMenu(self.theme_btn)
        self._theme_actions: dict[str, QAction] = {}
        for key, text, ic in (("system", "Match Windows", "monitor"), ("light", "Light", "sun"),
                              ("dark", "Dark", "moon")):
            a = menu.addAction(text)
            a.setCheckable(True)
            a.triggered.connect(lambda _=False, k=key: self.themeRequested.emit(k))
            self._theme_actions[key] = a
        popup_menu(self.theme_btn, menu)
        lay.addWidget(self.theme_btn)
        lay.addSpacing(6)
        self.user = QPushButton()
        self.user.setProperty("variant", "ghost")
        self.user.setCursor(Qt.CursorShape.PointingHandCursor)
        ul = QHBoxLayout(self.user)
        ul.setContentsMargins(6, 0, 10, 0)
        ul.setSpacing(8)
        self.avatar = Avatar("")
        ul.addWidget(self.avatar)
        self.user_name = label("", None)
        self.user_name.setStyleSheet("font-weight: 500;")
        ul.addWidget(self.user_name)
        self.user.setMinimumHeight(36)
        self.user.clicked.connect(self.settingsRequested.emit)
        self.user.setToolTip("Profile and settings")
        lay.addWidget(self.user)
        lay.addSpacing(10)
        from .window_chrome import WindowControls

        self.controls = WindowControls(height=56)   # frameless window: minimize / maximize / close live here
        lay.addWidget(self.controls)
        self.set_theme_mode("system")

    @property
    def project_switcher(self):
        return self.crumb_root

    def attach_projects(self, ctx) -> None:
        self.crumb_root.attach(ctx)

    def attach_announcements(self, center) -> None:
        self.bell.attach(center)

    def set_title(self, title: str) -> None:
        self.crumb.setText(title)

    def set_user(self, name: str) -> None:
        name = name or "You"
        self.avatar.set_name(name)
        self.user_name.setText(name.split()[0] if name else "You")
        self.user.setFixedWidth(self.user_name.sizeHint().width() + 60)

    def set_theme_mode(self, mode: str) -> None:
        for k, a in self._theme_actions.items():
            a.setChecked(k == mode)
        ic = {"system": "monitor", "light": "sun", "dark": "moon"}.get(mode, "monitor")
        icons.bind(self.theme_btn, ic, "text_muted", 16, active="text")

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(800, 56)
