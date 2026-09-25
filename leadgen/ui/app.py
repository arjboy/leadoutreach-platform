"""QApplication bootstrap."""
from __future__ import annotations

import os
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
        from .tray import TrayController
        ctx.tray = TrayController(ctx, w)
        ctx.tray.apply()
        if getattr(ctx.runtime, "recovered", None):
            n = len(ctx.runtime.recovered)
            ctx.toast(f"{n} message{'s' if n != 1 else ''} were interrupted last time and need your review "
                      "(Outreach). They were not resent.", "warning", timeout=10000)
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


def channel() -> str:
    """'dev' skips the license gate (dev builds, tests, source runs with LEADGEN_CHANNEL=dev); anything else = release."""
    return (os.environ.get("LEADGEN_CHANNEL") or "release").strip().lower()


def license_gate() -> str | None:
    """Startup license guard for the RELEASE channel. Returns None when the app may run, else the plain-language
    reason it must not (fails closed). The dev channel never imports or calls the licensing package."""
    if channel() == "dev":
        return None
    try:
        from ..licensing import guard
        from ..licensing.errors import LicenseError
    except Exception as e:  # noqa: BLE001 - a release build without its licensing package must not run
        return f"License check unavailable ({type(e).__name__})."
    try:
        guard.require_license()
    except LicenseError as e:
        return str(e) or "This copy of LeadGen is not licensed."
    except Exception as e:  # noqa: BLE001
        return f"License check failed ({type(e).__name__})."
    return None


def run(argv: list[str] | None = None) -> int:
    from ..db.repo import Repo

    app = create_app(argv)
    blocked = license_gate()
    if blocked:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, "LeadGen license", blocked)
        return 2
    repo = Repo()
    ctx, state = build(repo)
    win = state.get("window")
    if win is not None and "--minimized" in (argv or sys.argv) or "--minimized" in sys.argv:
        tray = getattr(ctx, "tray", None)
        if win is not None and tray is not None and tray.is_active():
            win.hide()
    app._leadgen_state = (ctx, state)  # keep references alive
    app.aboutToQuit.connect(lambda: shutdown(ctx))
    code = app.exec()
    shutdown(ctx)
    ctx.wait_all(3000)
    repo.close()
    return code
