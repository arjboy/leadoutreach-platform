"""QApplication bootstrap."""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt

try:  # must be imported BEFORE the QApplication exists (QtWebEngine shares the GL context)
    from PySide6 import QtWebEngineWidgets  # noqa: F401
except ImportError:  # pragma: no cover - WhatsApp needs it, the rest of the app does not
    QtWebEngineWidgets = None

from PySide6.QtWidgets import QApplication

from . import theme


def create_app(argv: list[str] | None = None) -> QApplication:
    app = QApplication.instance()
    if app is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        app = QApplication(argv if argv is not None else sys.argv[:1])
    app.setApplicationName("LeadGen")
    app.setApplicationDisplayName("LeadGen")
    app.setStyle("Fusion")
    theme.load_fonts()
    theme.manager()
    return app


def build(repo, show: bool = True):
    """Create context + either the first-run wizard or the main window. Returns (ctx, window, wizard)."""
    from .context import AppContext
    from .main_window import MainWindow
    from .pages.wizard import Wizard, first_run_needed

    from . import runtime
    from .pages import outreach as outreach_page

    ctx = AppContext(repo)
    # ONE shared runtime per process: lazy WhatsApp session (no Chromium yet), runner controller, scheduler
    runtime.attach(ctx)
    outreach_page.install_queue_hook()          # Leads "Add to outreach queue" -> the enqueue dialog
    theme.manager().set_mode(repo.get_setting("theme", "system") or "system")
    state = {"window": None, "wizard": None}

    def open_main() -> MainWindow:
        w = MainWindow(ctx)
        state["window"] = w
        if show:
            w.show()
        return w

    if first_run_needed(repo):
        wiz = Wizard(ctx)
        state["wizard"] = wiz

        def finished() -> None:
            open_main()
            wiz.close()
            wiz.deleteLater()
        wiz.done.connect(finished)
        if show:
            wiz.show()
    else:
        open_main()
    return ctx, state


def shutdown(ctx) -> None:
    """Stop runner threads, the scheduler and the WhatsApp session. Safe to call twice."""
    rt = getattr(ctx, "runtime", None)
    if rt is not None:
        rt.shutdown()


def run(argv: list[str] | None = None) -> int:
    from ..db.repo import Repo

    app = create_app(argv)
    repo = Repo()
    ctx, state = build(repo)
    app._leadgen_state = (ctx, state)  # keep references alive
    app.aboutToQuit.connect(lambda: shutdown(ctx))
    code = app.exec()
    shutdown(ctx)
    ctx.wait_all(3000)
    repo.close()
    return code
