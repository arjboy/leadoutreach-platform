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
    """'dev' skips the license gate; anything else is the release channel (unset, misspelled, empty: release).

    A SHIPPED (frozen) build never trusts the environment: it is 'dev' only when the executable itself is the dev
    build (LeadGen-DEV.exe, see build/build_portable.ps1), so an environment variable on a customer's PC cannot turn a
    release build into an unlicensed one. Source runs (tests, development) use LEADGEN_CHANNEL."""
    if getattr(sys, "frozen", False):
        return "dev" if os.path.basename(sys.executable).lower().startswith("leadgen-dev") else "release"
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
        try:
            guard.require_license()
        except LicenseError as e:
            if e.code != "offline_expired":
                raise
            # the 7-day offline window ran out: one online check may renew it (a revoked license is refused here)
            from ..licensing import client as license_client
            license_client.get_client().refresh_safe()
            guard.invalidate()
            guard.require_license(check_integrity=False)
    except LicenseError as e:
        return str(e) or "This copy of LeadGen is not licensed."
    except Exception as e:  # noqa: BLE001
        return f"License check failed ({type(e).__name__})."
    return None


def activate_license(key: str, share_usage: bool = True) -> str | None:
    """Release channel: activate ``key`` with the license server. None on success, else a plain-language reason."""
    try:
        from ..licensing import client, guard
        from ..licensing.errors import LicenseError
    except Exception as e:  # noqa: BLE001
        return f"License check unavailable ({type(e).__name__})."
    try:
        client.get_client().activate(key, stats_opt_in=bool(share_usage))
        guard.invalidate()
    except LicenseError as e:
        return str(e) or "That license key could not be activated."
    except Exception as e:  # noqa: BLE001
        return f"Activation failed ({type(e).__name__})."
    return None


_HARD_DENIALS = ("revoked", "expired", "machine_mismatch", "key_already_used", "bad_token", "tampered",
                 "clock_tampered", "integrity")


def start_license_background(app) -> None:
    """Release channel: count this launch, then check in with the license server now and about every 6 hours
    (renews the offline window, picks up revocation, sends the optional usage counts). A hard denial closes the app;
    plain network trouble never does (the offline grace covers it). Dev channel: does nothing."""
    if channel() == "dev":
        return
    try:
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWidgets import QMessageBox
        from ..licensing import client as license_client, refresher, usage
    except Exception:  # noqa: BLE001 - the startup gate already refused a build without licensing
        return
    c = license_client.get_client()
    try:
        usage.note_launch(c.store)
    except Exception:  # noqa: BLE001
        pass

    class _Bridge(QObject):
        status = Signal(object, object)

    bridge = _Bridge()

    def on_status(st, _err) -> None:
        bridge.status.emit(st, _err)         # worker thread -> queued to the UI thread

    def handle(st, _err) -> None:
        if not st.valid and st.reason in _HARD_DENIALS:
            QMessageBox.critical(None, "LeadGen license", st.message or "This copy of LeadGen is no longer licensed.")
            app.quit()

    bridge.status.connect(handle)
    worker = refresher.BackgroundRefresher(c, on_status)
    worker.start()
    app.aboutToQuit.connect(worker.stop)
    app._leadgen_license = (bridge, worker)   # keep alive


def _needs_activation_prompt(blocked: str) -> bool:
    """Offer the key prompt unless the block is a tamper/integrity failure (activating cannot fix those)."""
    low = blocked.lower()
    return not any(w in low for w in ("integrity", "tamper", "unavailable", "reinstall", "modified"))


def run(argv: list[str] | None = None) -> int:
    from ..db.repo import Repo

    app = create_app(argv)
    blocked = license_gate()
    share_choice: bool | None = None
    if blocked and _needs_activation_prompt(blocked):
        from .license_dialog import ActivationDialog

        def do_activate(key: str, share: bool) -> str | None:
            nonlocal share_choice
            err = activate_license(key, share)
            if err is None:
                share_choice = share
            return err
        dlg = ActivationDialog(blocked, do_activate)
        if dlg.exec() == ActivationDialog.DialogCode.Accepted:
            blocked = license_gate()
    if blocked:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, "LeadGen license", blocked)
        return 2
    repo = Repo()
    if share_choice is not None:
        from .. import usage_setting
        usage_setting.set_enabled(repo, share_choice)
    ctx, state = build(repo)
    win = state.get("window")
    if win is not None and "--minimized" in (argv or sys.argv) or "--minimized" in sys.argv:
        tray = getattr(ctx, "tray", None)
        if win is not None and tray is not None and tray.is_active():
            win.hide()
    app._leadgen_state = (ctx, state)  # keep references alive
    start_license_background(app)
    app.aboutToQuit.connect(lambda: shutdown(ctx))
    code = app.exec()
    shutdown(ctx)
    ctx.wait_all(3000)
    repo.close()
    return code
