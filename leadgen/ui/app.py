"""QApplication bootstrap."""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt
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

    ctx = AppContext(repo)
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


def run(argv: list[str] | None = None) -> int:
    from ..db.repo import Repo

    app = create_app(argv)
    repo = Repo()
    ctx, state = build(repo)
    app._leadgen_state = (ctx, state)  # keep references alive
    code = app.exec()
    ctx.wait_all(3000)
    repo.close()
    return code
