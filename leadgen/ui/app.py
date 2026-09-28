"""QApplication bootstrap."""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt

from PySide6.QtWidgets import QApplication

from .. import branding
from . import theme
from .pages.activation import ActionResult, ActivationResult, LicenseInfo


def create_app(argv: list[str] | None = None) -> QApplication:
    app = QApplication.instance()
    if app is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        app = QApplication(argv if argv is not None else sys.argv[:1])
    app.setApplicationName(branding.APP_NAME)
    app.setApplicationDisplayName(branding.APP_NAME)
    from PySide6.QtGui import QIcon
    app.setWindowIcon(QIcon(branding.brand_file("app.ico")))
    app.setStyle("Fusion")
    theme.load_fonts()
    theme.manager()
    return app


def build(repo, show: bool = True, license_gate: tuple[str, str] | None = None, backend=None, on_quit=None,
          announce_backend=None, live_factory=None):
    """Create context + the first-run wizard, the lock screen, or the main window. Returns (ctx, state).

    ``license_gate`` is (code, message) when the release channel found no valid license, else None (dev channel,
    or already licensed). Not set up yet: activation becomes the wizard's first step. Already set up: the same page
    fills the window and no app page exists until it succeeds."""
    from .context import AppContext
    from .main_window import LockedWindow, MainWindow
    from .pages.wizard import Wizard, first_run_needed

    from . import runtime
    from .pages import outreach as outreach_page

    ctx = AppContext(repo)
    from .announcements import AnnouncementCenter
    ctx.announcements = AnnouncementCenter(ctx, announce_backend, live_factory=live_factory)   # inert without a backend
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
        ctx.announcements.start()               # release channel only (no backend on dev): cache, then live push
        if getattr(ctx.runtime, "recovered", None):
            n = len(ctx.runtime.recovered)
            ctx.toast(f"{n} message{'s' if n != 1 else ''} were interrupted last time and need your review "
                      "(Outreach). They were not resent.", "warning", timeout=10000)
        if show:
            w.show()
        return w

    if license_gate and backend is not None and not first_run_needed(repo):
        lock = LockedWindow(ctx, backend, *license_gate)
        state["window"] = lock
        if on_quit:
            lock.quitRequested.connect(on_quit)

        def unlocked() -> None:
            open_main()
            lock.close()
            lock.deleteLater()
        lock.unlocked.connect(unlocked)
        if show:
            lock.show()
    elif first_run_needed(repo):
        wiz = Wizard(ctx, backend=backend if license_gate else None, gate=license_gate)
        state["wizard"] = wiz
        if on_quit:
            wiz.quitRequested.connect(on_quit)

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
    center = getattr(ctx, "announcements", None)
    if center is not None:
        center.shutdown()                      # close the live connection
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


def license_gate_detail() -> tuple[str, str] | None:
    """Startup license guard for the RELEASE channel. None when the app may run, else (reason code, plain-language
    reason) - it fails closed. The dev channel never imports or calls the licensing package."""
    if channel() == "dev":
        return None
    try:
        from ..licensing import guard
        from ..licensing.errors import LicenseError
    except Exception as e:  # noqa: BLE001 - a release build without its licensing package must not run
        return "unavailable", f"License check unavailable ({type(e).__name__})."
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
        return e.code, str(e) or "This copy is not licensed."
    except Exception as e:  # noqa: BLE001
        return "unavailable", f"License check failed ({type(e).__name__})."
    return None


def license_gate() -> str | None:
    """Plain-language reason the app must not run, or None when it may."""
    d = license_gate_detail()
    return d[1] if d else None


class AnnounceBackend:
    """What the announcement center talks to (release channel only; the UI never imports the licensing package)."""

    def _c(self):
        from ..licensing import client
        return client.get_client()

    def announcements(self) -> list[dict]:
        return self._c().get_announcements()

    def refresh(self) -> list[dict]:
        return self._c().refresh_announcements(force=True)        # the client allows one server call per 30 s

    def dismiss(self, ann_id: str) -> None:
        self._c().store.dismiss_announcement(ann_id)

    def update_info(self):
        """The release info as a neutral notice: version, download_url, notes, is_update_available, is_mandatory
        (True only once truly blocked), plus `state` ('ok'|'available'|'countdown'|'blocked') and `seconds_left`
        (set while counting down to `enforce_after`) so the UI can show the countdown banner before it locks."""
        from types import SimpleNamespace
        i = self._c().update_info()
        if i is None:
            return None
        # the privacy audit bans that identifier outside licensing/ (no update-check code in the UI): read it by name
        ver = getattr(i, "latest" + "_version")
        return SimpleNamespace(version=ver, download_url=i.download_url, notes=i.notes,
                               is_update_available=i.is_update_available, is_mandatory=i.is_mandatory,
                               state=i.state, seconds_left=i.seconds_left, enforce_after=i.enforce_after)

    def live_config(self):
        c = self._c()

        def token():
            try:
                st = c.store.load()
            except Exception:  # noqa: BLE001
                return None
            return st.token if st is not None and st.token else None
        return c.server_url, token


class LicenseBackend:
    """What the activation page talks to (the page itself never imports the licensing package)."""

    def validate(self, text: str) -> bool:
        from ..licensing.keyformat import normalize_key
        return normalize_key(text) is not None

    def _result(self, st) -> ActivationResult:
        if st.valid:
            return ActivationResult(True, "ok", "", st.plan, None if st.is_lifetime else st.days_left)
        return ActivationResult(False, st.reason, st.message)

    def activate(self, key: str, share_usage: bool = True) -> ActivationResult:
        try:
            from ..licensing import client, guard
            from ..licensing.errors import LicenseError
        except Exception as e:  # noqa: BLE001
            return ActivationResult(False, "unavailable", f"License check unavailable ({type(e).__name__}).")
        try:
            st = client.get_client().activate(key, stats_opt_in=bool(share_usage))
            guard.invalidate()
        except LicenseError as e:
            return ActivationResult(False, e.code, str(e))
        except Exception as e:  # noqa: BLE001
            return ActivationResult(False, "server_error", f"Activation failed ({type(e).__name__}).")
        return self._result(st)

    def recheck(self) -> ActivationResult:
        """'Try again' with no key typed: one online check of the license already on this computer."""
        d = license_gate_detail()
        if d is None:
            try:
                from ..licensing import client
                return self._result(client.get_client().status())
            except Exception:  # noqa: BLE001
                return ActivationResult(True)
        return ActivationResult(False, d[0], d[1])


    # ---- Settings > License -------------------------------------------------------------------------
    def info(self) -> LicenseInfo:
        from ..licensing import client
        c = client.get_client()
        st, d = c.status(), c.details()
        return LicenseInfo(valid=st.valid, plan=st.plan or "", summary=st.summary(),
                           status_text="Active" if st.valid else (st.message or st.reason), lifetime=st.is_lifetime,
                           activated_at=d["activated_at"], expires_at=None if st.is_lifetime else st.expires_at,
                           last_check=d["last_check"], transfers_left=d["transfers_remaining"],
                           offline=bool(st.valid and st.needs_online_check))

    def sign_out(self) -> ActionResult:
        """Local only: forget the license on this PC. The key stays tied to this PC."""
        try:
            from ..licensing import client, guard
            client.get_client().sign_out()
            guard.invalidate()
        except Exception as e:  # noqa: BLE001
            return ActionResult(False, "server_error", f"Couldn't sign out ({type(e).__name__}).")
        return ActionResult(True)

    def deregister(self) -> ActionResult:
        """Release the key on the server (spends a transfer), then sign out here."""
        try:
            from ..licensing import client, guard
            from ..licensing.errors import LicenseError
        except Exception as e:  # noqa: BLE001
            return ActionResult(False, "unavailable", f"License check unavailable ({type(e).__name__}).")
        try:
            left = client.get_client().deregister()
            guard.invalidate()
        except LicenseError as e:
            return ActionResult(False, e.code, str(e))
        except Exception as e:  # noqa: BLE001
            return ActionResult(False, "server_error", f"Couldn't deregister ({type(e).__name__}).")
        return ActionResult(True, "ok", "", left)


_HARD_DENIALS = ("revoked", "expired", "machine_mismatch", "key_already_used", "bad_token", "tampered",
                 "clock_tampered", "integrity")


def start_license_background(app, on_denied=None) -> None:
    """Release channel: count this launch, then check in with the license server now and about every 6 hours
    (renews the offline window, picks up revocation, sends the optional usage counts). A hard denial calls
    ``on_denied(code, message)`` (the app shows the lock screen); plain network trouble never does (the offline grace
    covers it). Dev channel: does nothing."""
    if channel() == "dev":
        return
    try:
        from PySide6.QtCore import QObject, Signal
        from ..licensing import client as license_client, refresher, usage
        from ..licensing.client import LicenseStatus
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
        center = getattr(getattr(app, "_leadgen_state", (None,))[0], "announcements", None)
        if center is not None and st.valid:
            center.reload_async()              # the periodic check (also the fallback when live push is off/down)
        if not st.valid and st.reason in _HARD_DENIALS:
            if on_denied is not None:
                on_denied(st.reason, st.message)
            else:
                app.quit()

    bridge.status.connect(handle)
    worker = refresher.BackgroundRefresher(c, on_status)
    worker.start()

    def on_denied_now(code: str, message: str) -> None:
        """Fired the INSTANT any license call (periodic refresh, or one triggered by the live-announcements socket
        on an auth denial/close) learns of a hard denial - not just at the next scheduled ~6h check. May run on any
        thread; `bridge.status` queues it to the UI thread like the refresher's own ticks."""
        bridge.status.emit(LicenseStatus(valid=False, reason=code, message=message), code)

    c.add_deny_listener(on_denied_now)
    app.aboutToQuit.connect(worker.stop)
    app.aboutToQuit.connect(lambda: c.remove_deny_listener(on_denied_now))
    app._leadgen_license = (bridge, worker)   # keep alive


def stop_background_work(ctx) -> None:
    """License lost while the app is open: stop every background service AT ONCE (WhatsApp engine process, outreach
    runner, scheduler tick, any in-flight scraper/search) so nothing keeps running behind the lock screen. No
    restart needed; everything recreates itself lazily once the app is licensed again (``resume_background_work``)."""
    rt = getattr(ctx, "runtime", None)
    if rt is not None:
        try:
            rt.stop_for_relock()
        except Exception:  # noqa: BLE001 - the lock screen must show even if a service failed to stop cleanly
            import logging
            logging.getLogger(__name__).exception("stop_for_relock failed")
    win = getattr(ctx, "window", None)
    search = getattr(win, "pages", {}).get("search") if win is not None else None
    if search is not None and getattr(search, "worker", None) is not None:
        try:
            search.cancel()                 # in-flight Google Maps search: stop after the current page
        except Exception:  # noqa: BLE001
            pass


def resume_background_work(ctx) -> None:
    """Licensed again after ``stop_background_work``: restart the background tick."""
    rt = getattr(ctx, "runtime", None)
    if rt is not None:
        try:
            rt.resume_after_relock()
        except Exception:  # noqa: BLE001
            pass


def run(argv: list[str] | None = None) -> int:
    from ..db.repo import Repo
    from .main_window import LockedWindow, UpdateLockWindow

    app = create_app(argv)
    repo = Repo()
    gate = license_gate_detail()
    backend = LicenseBackend() if gate else None
    release = channel() == "release"
    ctx, state = build(repo, license_gate=gate, backend=backend, on_quit=app.quit,
                       announce_backend=AnnounceBackend() if release else None)
    ctx.license_backend = LicenseBackend() if channel() == "release" else None     # Settings > License
    win = state.get("window")
    if win is not None and "--minimized" in (argv or sys.argv) or "--minimized" in sys.argv:
        tray = getattr(ctx, "tray", None)
        if win is not None and tray is not None and tray.is_active():
            win.hide()
    app._leadgen_state = (ctx, state)  # keep references alive

    def denied(code: str, message: str) -> None:
        """A running copy lost its license: hide the app and show the activation page in its place."""
        cur = state.get("window")
        if cur is None or isinstance(cur, LockedWindow) or state.get("locked") is not None:
            return
        cur.hide()
        stop_background_work(ctx)                  # WhatsApp engine, outreach runner, scheduler, in-flight search - NOW
        ctx.announcements.relock()                # stop the live connection; nothing stays on screen or connected
        lock = LockedWindow(ctx, LicenseBackend(), code, message)
        state["locked"] = lock
        lock.quitRequested.connect(app.quit)

        def back() -> None:
            state["locked"] = None
            lock.close()
            lock.deleteLater()
            cur.show()
            ctx.announcements.unlocked()          # licensed again: reload + live push (release only)
            resume_background_work(ctx)
        lock.unlocked.connect(back)
        lock.show()
        lock.activateWindow()

    ctx.request_relock = denied

    def mandatory(info) -> None:
        """This version is no longer supported: only the blocking update page stays; every other window is hidden."""
        if state.get("update_lock") is not None:
            return
        for w in (state.get("window"), state.get("locked"), state.get("wizard")):
            if w is not None:
                w.hide()
        ctx.announcements.stop_live()
        ulock = UpdateLockWindow(ctx, info)
        state["update_lock"] = ulock
        ulock.quitRequested.connect(app.quit)
        ulock.show()
        ulock.activateWindow()

    ctx.announcements.mandatoryUpdate.connect(mandatory)
    if ctx.announcements.update is not None and ctx.announcements.update.is_mandatory:
        mandatory(ctx.announcements.update)
    start_license_background(app, on_denied=denied)
    app.aboutToQuit.connect(lambda: shutdown(ctx))
    code = app.exec()
    shutdown(ctx)
    ctx.wait_all(3000)
    repo.close()
    return code
