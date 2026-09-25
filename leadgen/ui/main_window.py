"""Application shell: sidebar + top bar + stacked pages built from the page registry."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QByteArray, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

from .. import branding
from . import registry, theme
from .context import AppContext
from .widgets.window_chrome import ChromeMixin
from .widgets import CommandPalette, Command, Drawer, EmptyState, Sidebar, ToastManager, TopBar

BOTTOM_KEYS = ("settings",)


class ComingSoon(QWidget):
    def __init__(self, title: str, icon: str) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QVBoxLayout(self)
        lay.addWidget(EmptyState(f"{title} is on its way",
                                 "This part of LeadOutreach arrives in a later update. Your leads are ready for it.",
                                 kind="history"))


class LockedWindow(ChromeMixin, QMainWindow):
    """Shown instead of the app when a set-up copy has no valid license. It holds ONLY the activation page: no
    sidebar, no pages, nothing behind it (the real MainWindow is not built until activation succeeds)."""
    quitRequested = Signal()
    unlocked = Signal()

    def __init__(self, ctx: AppContext, backend, code: str | None, message: str = "") -> None:
        super().__init__()
        from .pages.activation import ActivationPage
        self.ctx = ctx
        self.setWindowTitle(branding.APP_NAME)
        self.setMinimumSize(860, 640)
        self.resize(1100, 700)
        root = QWidget()
        root.setObjectName("AppRoot")
        root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(40, 32, 40, 32)
        self.page = ActivationPage(ctx, backend, code, message)
        lay.addWidget(self.page)
        self.page.activated.connect(lambda _r: self.unlocked.emit())
        self.page.quitRequested.connect(self.quitRequested.emit)
        self.page.focus_key()
        self.init_chrome(caption_h=40)          # frameless: floating minimize/maximize/close, header is draggable


class UpdateLockWindow(ChromeMixin, QMainWindow):
    """A build that is no longer supported: ONLY the blocking update page, no app pages behind it."""
    quitRequested = Signal()

    def __init__(self, ctx: AppContext, info=None) -> None:
        super().__init__()
        from .pages.update_lock import UpdateLockPage
        self.ctx = ctx
        self.setWindowTitle(branding.APP_NAME)
        self.setMinimumSize(860, 640)
        self.resize(1100, 700)
        root = QWidget()
        root.setObjectName("AppRoot")
        root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(40, 32, 40, 32)
        self.page = UpdateLockPage(info)
        lay.addWidget(self.page)
        self.page.quitRequested.connect(self.quitRequested.emit)
        self.init_chrome(caption_h=40)


class MainWindow(ChromeMixin, QMainWindow):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        ctx.window = self
        self.setWindowTitle(branding.APP_NAME)
        self.setMinimumSize(1100, 700)
        registry.load_extensions()
        from .pages import register_core_pages
        register_core_pages()

        root = QWidget()
        root.setObjectName("AppRoot")
        root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCentralWidget(root)
        hl = QHBoxLayout(root)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(0)
        self.sidebar = Sidebar()
        hl.addWidget(self.sidebar)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.topbar = TopBar()
        self.topbar.attach_projects(ctx)
        rl.addWidget(self.topbar)
        from .widgets.notifications import UpdateBanner

        center = getattr(ctx, "announcements", None)
        self.update_banner = None
        if center is not None:
            self.topbar.attach_announcements(center)
            self.update_banner = UpdateBanner(center, branding.APP_NAME)
            rl.addWidget(self.update_banner)
        self.content = QWidget()
        self.content.setObjectName("PageHost")
        self.content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        cl = QVBoxLayout(self.content)
        cl.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        cl.addWidget(self.stack)
        rl.addWidget(self.content, 1)
        hl.addWidget(right, 1)

        self.toasts = ToastManager(root)
        ctx.toasts = self.toasts
        self.drawer = Drawer(self.content)
        self.palette = CommandPalette(root)

        self.pages: dict[str, QWidget] = {}
        self.current_key: str | None = None
        self._specs = {s.key: s for s in registry.pages()}
        self._build_nav()

        self.sidebar.navigate.connect(self.navigate)
        self.sidebar.collapsedChanged.connect(lambda c: ctx.set_setting("ui.sidebar_collapsed", int(c)))
        self.topbar.searchSubmitted.connect(self._global_search)
        self.topbar.themeRequested.connect(self.set_theme_mode)
        self.topbar.paletteRequested.connect(self.open_palette)
        self.topbar.settingsRequested.connect(lambda: self.navigate("settings"))
        ctx.navigateRequested.connect(self._on_nav_request)
        ctx.settingsChanged.connect(self._on_setting)
        theme.on_change(lambda *_: self.topbar.set_theme_mode(theme.manager().mode), self)

        self._shortcuts()
        self.init_chrome(self.topbar.controls)   # frameless: the top bar carries the window buttons
        self._restore()

    # ---- nav ---------------------------------------------------------------
    def _nav_specs(self) -> list[registry.PageSpec]:
        return [s for s in registry.pages() if s.key not in BOTTOM_KEYS]

    def _build_nav(self) -> None:
        self.sidebar.clear_items()
        n = 0
        for spec in self._nav_specs():
            hint = ""
            if spec.available:
                n += 1
                hint = ""
            self.sidebar.add_item(spec.key, spec.title, spec.icon, enabled=spec.available, hint=hint)
        for key in BOTTOM_KEYS:
            spec = registry.page(key)
            if spec:
                self.sidebar.add_item(spec.key, spec.title, spec.icon, enabled=True, bottom=True)

    def shortcut_keys(self) -> list[str]:
        return [s.key for s in self._nav_specs() if s.available] + [k for k in BOTTOM_KEYS if registry.page(k)]

    def page(self, key: str) -> QWidget | None:
        spec = registry.page(key)
        if key in self.pages:
            return self.pages[key]
        if spec is None or spec.factory is None:
            planned = {k: (t, i) for k, t, i, _ in registry.PLANNED_PAGES}
            if key not in planned:
                return None
            w = ComingSoon(*planned[key])
        else:
            w = spec.factory(self.ctx)
        self.pages[key] = w
        self.stack.addWidget(w)
        return w

    def navigate(self, key: str, payload: dict[str, Any] | None = None) -> bool:
        spec = registry.page(key)
        if spec is None or not spec.available:
            return False
        w = self.page(key)
        if w is None:
            return False
        if self.drawer.is_open():
            self.drawer.close_drawer()
        self.stack.setCurrentWidget(w)
        self.current_key = key
        self.sidebar.set_active(key)
        self.topbar.set_title(spec.title)
        self.ctx.set_setting("ui.last_page", key)
        if hasattr(w, "on_show"):
            w.on_show()
        if payload and hasattr(w, "on_navigate"):
            w.on_navigate(payload)
        return True

    def _on_nav_request(self, key: str, payload: object) -> None:
        self.navigate(key, payload if isinstance(payload, dict) else None)

    def current_page(self) -> QWidget | None:
        return self.pages.get(self.current_key) if self.current_key else None

    def open_notifications(self) -> None:
        self.topbar.bell.open_panel()

    def _global_search(self, text: str) -> None:
        self.navigate("leads", {"text": text})

    # ---- theme ---------------------------------------------------------------
    def set_theme_mode(self, mode: str) -> None:
        theme.manager().set_mode(mode)
        self.ctx.set_setting("theme", mode)
        self.topbar.set_theme_mode(mode)

    def _on_setting(self, key: str) -> None:
        if key == "user_name":
            self.topbar.set_user(self.ctx.setting("user_name", "") or "")

    # ---- palette / shortcuts --------------------------------------------------
    def commands(self) -> list[Command]:
        cmds: list[Command] = []
        for i, key in enumerate(self.shortcut_keys(), 1):
            s = registry.page(key)
            cmds.append(Command(f"Go to {s.title}", "Navigate", s.icon, lambda k=key: self.navigate(k),
                                f"Ctrl+{i}" if i <= 9 else "", s.key))
        cmds += [
            Command("Find new leads", "Actions", "search", lambda: self.navigate("search"), "", "scrape maps run"),
            Command("Export leads", "Actions", "download", self.export_current, "Ctrl+E", "csv xlsx"),
            Command("Import leads from CSV or Excel", "Actions", "upload",
                    lambda: self.navigate("leads", {"action": "import"}), "", "xlsx upload"),
            Command("Show high-priority leads", "Views", "flame",
                    lambda: self.navigate("leads", {"filters": {"score": ["High"]}}), "", "hot score"),
            Command("Show leads without a website", "Views", "globe",
                    lambda: self.navigate("leads", {"filters": {"has_website": False}}), "", "no site"),
            Command("Switch to dark theme", "Appearance", "moon", lambda: self.set_theme_mode("dark")),
            Command("Switch to light theme", "Appearance", "sun", lambda: self.set_theme_mode("light")),
            Command("Match Windows theme", "Appearance", "monitor", lambda: self.set_theme_mode("system")),
            Command("Switch project…", "Projects", "layers", self.switch_project_dialog, "", "change active"),
            Command("New project…", "Projects", "plus", lambda: self.new_project(), "", "create"),
            Command("Toggle sidebar", "Appearance", "panel-left", self.sidebar.toggle),
            Command("Back up database now", "Data", "archive",
                    lambda: self.navigate("settings", {"action": "backup"}), "", "backup"),
        ]
        try:
            for pr in self.ctx.repo.list_projects()[:12]:
                cmds.append(Command(f"Switch to {pr['name']}", "Projects", "folder",
                                    lambda pid=pr["id"]: self.ctx.set_active_project(pid), "", "project"))
        except Exception:
            pass
        page = self.current_page()
        if page is not None and hasattr(page, "commands"):
            cmds += page.commands()
        return cmds

    # ---- projects ----------------------------------------------------------------
    def switch_project_dialog(self) -> None:
        from .project_dialogs import ALL, ProjectPickerDialog

        ok, pid = ProjectPickerDialog.ask(self, self.ctx, "Switch project",
                                          "Every page follows the project you pick.", "Switch",
                                          preselect=self.ctx.active_project_id, allow_all=True, allow_new=False,
                                          icon="layers")
        if ok:
            self.ctx.set_active_project(None if pid == ALL else pid)

    def new_project(self, activate: bool = True) -> int | None:
        from . import project_actions

        return project_actions.new_project(self.ctx, self, activate=activate)

    def open_palette(self) -> None:
        self.palette.set_commands(self.commands())
        self.palette.open()

    def export_current(self) -> None:
        page = self.current_page()
        if page is not None and hasattr(page, "export") and page.export():
            return
        self.navigate("leads", {"action": "export"})

    def focus_search(self) -> None:
        page = self.current_page()
        if page is not None and hasattr(page, "focus_search") and page.focus_search():
            return
        self.topbar.search.setFocus()
        self.topbar.search.selectAll()

    def _shortcuts(self) -> None:
        def sc(seq: str, fn) -> None:
            s = QShortcut(QKeySequence(seq), self)
            s.setContext(Qt.ShortcutContext.WindowShortcut)
            s.activated.connect(fn)

        sc("Ctrl+K", self.open_palette)
        sc("Ctrl+F", self.focus_search)
        sc("Ctrl+E", self.export_current)
        sc("Ctrl+B", self.sidebar.toggle)
        for i in range(1, 10):
            sc(f"Ctrl+{i}", lambda i=i: self._nav_index(i))

    def _nav_index(self, i: int) -> None:
        keys = self.shortcut_keys()
        if 0 < i <= len(keys):
            self.navigate(keys[i - 1])

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Escape:
            if self.palette.isVisible():
                self.palette.hide()
                return
            if self.drawer.is_open():
                self.drawer.close_drawer()
                return
        super().keyPressEvent(e)

    # ---- persistence -----------------------------------------------------------
    def _restore(self) -> None:
        geo = self.ctx.setting("ui.geometry")
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        else:
            self.resize(1360, 860)
        self.sidebar.set_collapsed(self.ctx.setting("ui.sidebar_collapsed", "0") == "1", animate=False)
        self.topbar.set_user(self.ctx.setting("user_name", "") or "")
        self.topbar.set_theme_mode(theme.manager().mode)
        last = self.ctx.setting("ui.last_page", "dashboard") or "dashboard"
        if not self.navigate(last):
            self.navigate("dashboard")

    def save_state(self) -> None:
        self.ctx.set_setting("ui.geometry", bytes(self.saveGeometry().toBase64()).decode())
        for w in self.pages.values():
            if hasattr(w, "save_state"):
                w.save_state()

    def closeEvent(self, e) -> None:  # noqa: N802
        tray = getattr(self.ctx, "tray", None)
        if tray is not None and tray.should_hide_on_close():
            e.ignore()
            self.hide()
            tray.hidden_to_tray()
            return
        try:
            self.save_state()
        finally:
            self.ctx.wait_all(3000)
        super().closeEvent(e)
