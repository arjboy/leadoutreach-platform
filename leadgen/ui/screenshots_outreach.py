"""Dev-only: render the Outreach, Campaigns and WhatsApp/Email settings screens offscreen (both themes).

    python -m leadgen.ui.screenshots_outreach docs/screens [only-substring]

Complements ``screenshots.py`` (which renders the core pages). Runs against throw-away databases with synthetic data.
WhatsApp/email "connected" states come from fakes: a stub session for Outreach, and the real session pointed at
the local fake WhatsApp page (tests/fixtures) for Settings > WhatsApp.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal  # noqa: E402

from . import theme  # noqa: E402
from .screenshots import SIZE, grab, pump, settle  # noqa: E402



class FakeSession(QObject):
    """Just enough of WhatsAppSession for the Outreach page: no Chromium."""
    statusChanged = Signal(str)
    detailChanged = Signal(str)
    qrChanged = Signal()
    sendFinished = Signal(str, bool, str)

    def __init__(self, status: str = "connected", detail: str = "Connected as +91 98765 43210") -> None:
        super().__init__()
        self.status, self.detail = status, detail
        self._started = True

    def set(self, status: str, detail: str = "") -> None:
        self.status, self.detail = status, detail
        self.statusChanged.emit(status)

    def is_connected(self) -> bool:
        return self.status == "connected"

    def has_saved_login(self) -> bool:
        return True

    def start(self) -> None:
        pass

    def shutdown(self) -> None:
        pass


class FakeSender:
    def __init__(self, *_a, **_k) -> None:
        pass

    def send_fn(self, item, lead):
        return True, None


def flush() -> None:
    """Process deferred deletes (scrims, closed dialogs) that pump() does not run."""
    pump(60)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    pump(60)


def ts(minutes_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")


def seed(repo, big: bool = True) -> dict:
    """Two projects, synthetic leads, templates, campaigns and a mixed-status queue. Returns useful ids."""
    from ..devtools import populate
    from ..services import outreach

    repo.set_setting("first_run_done", "1")
    repo.set_setting("user_name", "Arth Sharma")
    repo.set_setting("my_name", "Arth")
    repo.set_setting("my_signature", "Arth Sharma, Brightside Studio")
    repo.set_setting("whatsapp.notice_ack", "1")
    pa = repo.create_project("Pune dentists", client="Smile Co")
    pb = repo.create_project("Jaipur salons")
    populate(repo, 900 if big else 120, project_id=[pa, pb])
    repo.set_active_project_id(pa)
    names = ["Sunrise Dental Clinic", "Smile Studio", "Dr. Mehta's Dental Care", "Pearl Dental Hub", "Bright Teeth",
             "Kothrud Dentistry", "Aundh Dental Point", "Whitefang Clinic", "Perfect Smile", "Toothsmith",
             "Baner Dental Care", "Happy Molars", "The Dental Loft", "Orthodent Pune", "Nova Dental",
             "Camp Dental Centre", "Royal Dentistry", "Deccan Smile Lab", "Hinjewadi Dental", "Molar Magic",
             "Shivaji Nagar Dentist", "Viman Nagar Dental", "Enamel Experts", "City Dental Point", "Crown & Bridge",
             "Wakad Smiles", "Denta Care", "Gentle Touch Dental"]
    ids = []
    for i, n in enumerate(names):
        lid, _ = repo.upsert_lead({"name": n, "phone": f"98{20000000 + i * 7919:08d}", "city": "Pune",
                                   "niche": "Dentist", "email": f"contact{i}@{n.split()[0].lower().strip(chr(39))}.in"
                                   if i % 2 == 0 else "", "rating": 4.0 + (i % 10) / 10,
                                   "website": "" if i % 3 else "smile.in"}, project_id=pa)
        ids.append(lid)
    # templates
    wa_t = repo.add_template("Friendly intro", "whatsapp",
                             "Hi {first_name}, this is {my_name}. I noticed {name} in {city} and had a quick idea "
                             "that could help you get more patients. Happy to share it here if you're interested?"
                             "\n\n{my_signature}")
    repo.add_template("Follow-up after 3 days", "whatsapp",
                      "Hi {first_name}, just checking you saw my earlier note about {name}. Worth a quick chat?")
    em_t = repo.add_template("Website audit offer", "email",
                             "Hi {first_name},\n\nI took a look at {name} online and found three quick wins that "
                             "could bring you more {niche} enquiries in {city}. Can I send them over?\n\nBest,\n"
                             "{my_name}\n{my_signature}", "Quick idea for {name}")
    repo.add_template("Gentle follow-up", "email", "Hi {first_name},\n\nFollowing up on my earlier email.\n\n{my_name}",
                      "Re: quick idea for {name}")
    # campaigns + queue
    c1 = repo.create_campaign("Pune dentists, September", "whatsapp", wa_t, pa, "active")
    c2 = repo.create_campaign("Website audit outreach", "email", em_t, pa, "active")
    repo.create_campaign("Spring festival promo", "whatsapp", wa_t, pa, "draft")
    outreach.enqueue(repo, ids[:26], "whatsapp", template_id=wa_t, campaign_id=c1, project_id=pa)
    outreach.enqueue(repo, [i for k, i in enumerate(ids) if k % 2 == 0], "email", template_id=em_t, campaign_id=c2,
                     project_id=pa)
    for ch in ("whatsapp", "email"):
        items = repo.list_queue(ch, limit=500)
        for k, it in enumerate(items):
            if k < 9:
                repo.set_queue_status(it["id"], "sent", "", sent_at=ts(8 + k * 17))
                repo.update_lead(it["lead_id"], {"pipeline": "Contacted", "status": "sent", "last_contacted": ts(8 + k * 17)})
            elif k == 9:
                repo.set_queue_status(it["id"], "failed", "invalid_number" if ch == "whatsapp" else
                                      "Recipient address rejected by the mail server")
            elif k == 10 and ch == "whatsapp":
                repo.set_queue_status(it["id"], "failed", "chat_open_timeout")
            elif k == 11:
                repo.set_queue_status(it["id"], "skipped", "suppressed")
            elif k == 12:
                repo.set_queue_status(it["id"], "skipped", "cancelled")
            elif k == 13 and ch == "whatsapp":
                repo.set_queue_status(it["id"], "sending", "")
    repo.add_suppression(phone=repo.get_lead(ids[26])["phone_norm"], reason="asked to stop")
    return {"pa": pa, "pb": pb, "ids": ids, "wa_t": wa_t, "em_t": em_t, "c1": c1, "c2": c2}


def add_smtp_account(repo, email: str = "arth@brightside.studio") -> None:
    from ..services import email_auth
    acc = email_auth.Account(id=email_auth.account_id("smtp", email), provider="smtp", email=email,
                             display_name="Arth Sharma", smtp_host="smtp.gmail.com", smtp_port=465,
                             smtp_security="ssl", smtp_username=email)
    email_auth._save(repo, [acc])
    repo.set_setting("email_default_account", acc.id)


def _window(repo, mode: str, connected: bool):
    from . import runtime
    from .context import AppContext
    from .main_window import MainWindow

    repo.set_setting("theme", mode)
    ctx = AppContext(repo)
    rt = runtime.attach(ctx, session_factory=(lambda: FakeSession()) if connected else (lambda: FakeSession(
        "logged_out", "")), sender_factory=FakeSender, autostart_timer=False)
    if connected:
        rt.whatsapp_session()
    win = MainWindow(ctx)
    win.resize(*SIZE)
    win.show()
    return ctx, win, rt


def _close(ctx, win, rt) -> None:
    rt.shutdown()
    ctx.wait_all(3000)
    win.close()
    win.deleteLater()
    pump(80)


def _state(ctl, ch: str, **kw) -> None:
    from .runtime import ChannelState
    ctl.states[ch] = ChannelState(**kw)
    ctl.statusChanged.emit(ch)


def _shot(win, ctx, out: Path, name: str, shots: list[Path], only: str | None) -> None:
    if only and only not in name:
        return
    settle(ctx)
    flush()
    for t in list(win.toasts.toasts):
        t.dismiss()
    pump(250)
    shots.append(grab(win, out / f"{name}.png"))


def run(out_dir: str, only: str | None = None) -> list[Path]:
    from ..db.repo import Repo
    from .app import create_app

    create_app()
    out = Path(out_dir)
    shots: list[Path] = []
    tm = theme.manager()
    tmp = tempfile.TemporaryDirectory(prefix="leadgen-f2-shots-", ignore_cleanup_errors=True)
    base = Path(tmp.name)
    os.environ["LEADGEN_DATA_DIR"] = str(base / "data")
    repo = Repo(base / "pop.db")
    info = seed(repo)
    empty = Repo(base / "empty.db")
    empty.set_setting("first_run_done", "1")
    empty.set_setting("user_name", "Arth Sharma")
    empty.set_setting("whatsapp.notice_ack", "1")
    try:
        for mode in ("dark", "light"):
            tm.set_mode(mode)
            t = mode
            # ---- WhatsApp, not connected (risk notice still showing) -----------------------------------
            repo.set_setting("whatsapp.notice_ack", "")
            ctx, win, rt = _window(repo, mode, connected=False)
            rt._session = None      # nothing started yet
            win.navigate("outreach")
            win.pages["outreach"].show_channel("whatsapp")
            _shot(win, ctx, out, f"{t}-populated-outreach-whatsapp-notconnected", shots, only)
            win.resize(1100, 720)
            _shot(win, ctx, out, f"{t}-populated-outreach-1100px", shots, only)
            win.resize(*SIZE)
            _close(ctx, win, rt)
            repo.set_setting("whatsapp.notice_ack", "1")

            # ---- WhatsApp connected: states -----------------------------------------------------
            ctx, win, rt = _window(repo, mode, connected=True)
            win.navigate("outreach")
            page = win.pages["outreach"]
            ctl = rt.controller
            page.show_channel("whatsapp")
            _shot(win, ctx, out, f"{t}-populated-outreach-whatsapp-queue", shots, only)
            _state(ctl, "whatsapp", state="running", waiting_reason="delay", wait_until=time.monotonic() + 73,
                   sent=3)
            ctl.workers["whatsapp"] = None  # marks 'active' for the button state only
            _shot(win, ctx, out, f"{t}-populated-outreach-runner-waiting", shots, only)
            _state(ctl, "whatsapp", state="running", waiting_reason="quiet_hours")
            _shot(win, ctx, out, f"{t}-populated-outreach-runner-quiet", shots, only)
            _state(ctl, "whatsapp", state="paused")
            _shot(win, ctx, out, f"{t}-populated-outreach-runner-paused", shots, only)
            ctl.workers.pop("whatsapp", None)
            repo.set_setting("limits.whatsapp", '{"daily_cap": 9}')
            _state(ctl, "whatsapp", state="finished", reason="daily_cap", message="Daily limit reached")
            _shot(win, ctx, out, f"{t}-populated-outreach-runner-cap", shots, only)
            repo.set_setting("limits.whatsapp", "")
            _state(ctl, "whatsapp")
            v = page.view("whatsapp")
            v.queue.filter.set_value("failed")
            v.queue._apply()
            _shot(win, ctx, out, f"{t}-populated-outreach-queue-failed", shots, only)
            v.queue.filter.set_value("all")
            v.queue._apply()
            v.queue.table.selectRow(2)
            v.queue.table.selectRow(3)
            v.queue.b_optbox.click()
            v.queue.optbox.edit.setPlainText("[10:21] +91 98200 07919: STOP\n+91 98200 15838 - please unsubscribe me")
            _shot(win, ctx, out, f"{t}-populated-outreach-optout", shots, only)
            v.queue.b_optbox.click()
            v.queue.table.clearSelection()
            v.show_section("templates")
            _shot(win, ctx, out, f"{t}-populated-outreach-whatsapp-templates", shots, only)
            v.show_section("queue")
            page.show_channel("email")
            _shot(win, ctx, out, f"{t}-populated-outreach-email-notconnected", shots, only)
            add_smtp_account(repo)
            page.view("email").refresh_connection()
            page.view("email").queue._apply()
            _shot(win, ctx, out, f"{t}-populated-outreach-email-queue", shots, only)
            page.view("email").show_section("templates")
            _shot(win, ctx, out, f"{t}-populated-outreach-email-templates", shots, only)
            page.view("email").show_section("queue")
            # add-to-queue dialog with skip reasons
            if not only or "enqueue" in only:
                from .pages.outreach import open_enqueue
                lead_ids = info["ids"][:26] + info["ids"][24:30]
                dlg = open_enqueue(ctx, lead_ids, run=False)
                dlg.show()
                dlg.template.setCurrentIndex(1)
                for _ in range(80):
                    pump(50)
                    if dlg.plan is not None and dlg.ok_btn.text() != "Add to queue" or not ctx._workers:
                        break
                settle(ctx)
                dlg.adjustSize()
                pump(300)
                shots.append(grab(dlg, out / f"{t}-populated-outreach-enqueue-dialog.png"))
                dlg.reject()
                dlg2 = open_enqueue(ctx, lead_ids, run=False)
                dlg2.channel_seg.set_value("email")
                dlg2._channel_changed("email")
                dlg2.show()
                settle(ctx)
                dlg2.adjustSize()
                pump(300)
                shots.append(grab(dlg2, out / f"{t}-populated-outreach-enqueue-dialog-email.png"))
                dlg2.reject()
                pump(100)
            # ---- Campaigns ------------------------------------------------------------------------
            if not only or "campaigns" in only:
                win.navigate("campaigns")
                _shot(win, ctx, out, f"{t}-populated-campaigns", shots, only)
                win.resize(1100, 720)
                _shot(win, ctx, out, f"{t}-populated-campaigns-1100px", shots, only)
                win.resize(*SIZE)
            # ---- Settings ------------------------------------------------------------------------
            win.navigate("settings")
            st = win.pages["settings"]
            st.show_section("email")
            _shot(win, ctx, out, f"{t}-populated-settings-email", shots, only)
            if not only or "whatsapp-notstarted" in only:
                from ..services.whatsapp import WhatsAppSession
                rt._session = None          # swap the stub for a real (never started) session: the panel needs the accounts API
                rt._session_factory = lambda: WhatsAppSession(repo=repo)
                rt.panels.clear()
                st.show_section("whatsapp")
                pump(300)
            _shot(win, ctx, out, f"{t}-populated-settings-whatsapp-notstarted", shots, only)
            st.show_section("general")
            _close(ctx, win, rt)
            # remove the fake email account again for the next theme's "not connected" shot
            from ..services import email_auth
            email_auth._save(repo, [])

            # ---- empty repo ------------------------------------------------------------------------
            ctx, win, rt = _window(empty, mode, connected=False)
            win.navigate("outreach")
            _shot(win, ctx, out, f"{t}-empty-outreach", shots, only)
            if not only or "campaigns" in only:
                win.navigate("campaigns")
                _shot(win, ctx, out, f"{t}-empty-campaigns", shots, only)
            _close(ctx, win, rt)
    finally:
        empty.close()
        repo.close()
        tmp.cleanup()
    return shots


def run_settings_connected(out_dir: str, only: str | None = None) -> list[Path]:
    """Settings > WhatsApp in the 'Connected' state: the REAL session against an in-process fake engine (no network)."""
    from ..db.repo import Repo
    from ..services.whatsapp import WhatsAppSession
    from . import runtime
    from .app import create_app
    from .context import AppContext
    from .main_window import MainWindow

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tests.fake_bridge import FakeBridge

    create_app()
    out = Path(out_dir)
    shots: list[Path] = []
    tm = theme.manager()
    tmp = tempfile.TemporaryDirectory(prefix="leadgen-f2-wa-", ignore_cleanup_errors=True)
    base = Path(tmp.name)
    os.environ["LEADGEN_DATA_DIR"] = str(base / "data")
    repo = Repo(base / "wa.db")
    repo.set_setting("first_run_done", "1")
    repo.set_setting("user_name", "Arth Sharma")
    bridge = FakeBridge()
    a1 = repo.add_wa_account("Sales phone")
    a2 = repo.add_wa_account("Backup number")
    repo.set_active_wa_account(a1)
    bridge.set_state(str(a1), "connected", phone="919876543210", hasAuth=True)
    bridge.set_state(str(a2), "connected", phone="919811122233", hasAuth=True)
    try:
        for mode in ("dark", "light"):
            tm.set_mode(mode)
            ctx = AppContext(repo)
            rt = runtime.attach(ctx, session_factory=lambda: WhatsAppSession(
                repo=repo, engine=bridge.engine(), poll_s=0.1), autostart_timer=False)
            win = MainWindow(ctx)
            win.resize(*SIZE)
            win.show()
            win.navigate("settings")
            st = win.pages["settings"]
            st.show_section("whatsapp")
            pump(200)
            st.sections["whatsapp"].ensure().session.start()
            end = time.monotonic() + 15
            while time.monotonic() < end and not rt.whatsapp_session().is_connected():
                pump(100)
            settle(ctx)
            for tt in list(win.toasts.toasts):
                tt.dismiss()
            pump(300)
            shots.append(grab(win, out / f"{mode}-populated-settings-whatsapp-connected.png"))
            rt.shutdown()
            ctx.wait_all(3000)
            win.close()
            win.deleteLater()
            pump(100)
    finally:
        bridge.close()
        repo.close()
        tmp.cleanup()
    return shots


if __name__ == "__main__":
    a = sys.argv[1] if len(sys.argv) > 1 else "docs/screens"
    o = sys.argv[2] if len(sys.argv) > 2 else None
    res = run(a, o)
    res += run_o(a, o)
    if not o or "connected" in o:
        res += run_settings_connected(a, o)
    for p in res:
        print(p)


def _seed_history(repo, info) -> dict:
    """Sent-per-day history, failures, a needs-review item, prior contacts, two WhatsApp accounts, a schedule."""
    from ..services import outreach
    a1 = repo.add_wa_account("Sales phone")
    a2 = repo.add_wa_account("Backup number")
    repo.update_wa_account(a1, phone="919876543210", daily_cap=30)
    repo.update_wa_account(a2, phone="919811122233", daily_cap=20)
    repo.set_wa_status(a1, "connected")
    repo.set_wa_status(a2, "logged_out")
    repo.set_active_wa_account(a1)
    ids = info["ids"]
    for k, lid in enumerate(ids[26:28]):
        pass
    # 12 days of sends attributed to accounts
    lead_rows = repo.list_queue("whatsapp", "sent", limit=500)
    for k, it in enumerate(lead_rows):
        day = k % 9
        stamp = ts(60 * 24 * day + 30)
        acct = str(a1 if k % 3 else a2)
        repo._q("SELECT 1")
        repo.db.conn().execute("UPDATE outreach_queue SET sent_at = ?, updated_at = ?, account_id = ? WHERE id = ?",
                               (stamp, stamp, acct, it["id"]))
        repo.add_contact(it["lead_id"], "whatsapp", repo.get_lead(it["lead_id"])["phone_norm"], acct, stamp, "sent",
                         it["id"], it["campaign_id"], repo.get_lead(it["lead_id"])["project_id"])
    pend = repo.list_queue("whatsapp", "pending", limit=6)
    q1, q2 = pend[0]["id"], pend[1]["id"]
    repo.set_queue_status(q1, "failed", "WhatsApp is limiting this account right now.", error_code="rate_limited",
                          at=ts(35))
    repo.claim_queue_item(q2, "att", str(a1), at=ts(120))
    repo.interrupted_to_review("whatsapp", outreach.INTERRUPTED_MESSAGE)
    outreach.save_run_state(repo, "whatsapp", {"state": "fault", "code": "rate_limited", "ts": ts(35),
                                              "message": "WhatsApp is limiting this account right now.",
                                              "params": {"max_messages": 20}})
    from ..services import scheduler
    sid = scheduler.Scheduler(repo).add_schedule(
        name="Morning push", kind="weekly", time_hhmm="10:00", weekdays="0,1,2,3,4", channel="whatsapp", count=20,
        source_mode="fresh", template_id=info["wa_t"], project_id=info["pa"], accounts=f'["{a1}","{a2}"]', rotate=1)
    scheduler.Scheduler(repo).add_schedule(name="Weekly follow-up", kind="cron", cron_expr="30 15 * * 1,4",
                                           channel="whatsapp", count=10, source_mode="queue")
    repo.add_schedule_run(sid, ts(60 * 24 + 20), status="done", reason="")
    repo.update_schedule_run(1, sent=18, failed=1, skipped=1, finished_at=ts(60 * 23))
    repo.add_schedule_run(sid, ts(60 * 48 + 20), status="skipped",
                          reason="Missed: LeadGen was not running at 10:00 (more than 60 min late)")
    return {"a1": a1, "a2": a2, "sid": sid}


def run_o(out_dir: str, only: str | None = None) -> list[Path]:
    """Milestone O screens: status panel, banners, chips, privacy, pre-flight, warning dialog, schedules."""
    from ..db.repo import Repo
    from ..services import history_check
    from .app import create_app

    create_app()
    out = Path(out_dir)
    shots: list[Path] = []
    tm = theme.manager()
    tmp = tempfile.TemporaryDirectory(prefix="leadgen-o-shots-", ignore_cleanup_errors=True)
    base = Path(tmp.name)
    os.environ["LEADGEN_DATA_DIR"] = str(base / "data")
    repo = Repo(base / "o.db")
    info = seed(repo)
    extra = _seed_history(repo, info)
    try:
        for mode in ("dark", "light"):
            tm.set_mode(mode)
            t = mode
            ctx, win, rt = _window(repo, mode, connected=True)
            win.resize(1440, 1700)
            win.navigate("outreach")
            page = win.pages["outreach"]
            page.show_channel("whatsapp")
            page.refresh_all()
            _shot(win, ctx, out, f"{t}-populated-outreach-status-panel", shots, only)
            page.privacy.set_collapsed(True)
            win.resize(*SIZE)
            _shot(win, ctx, out, f"{t}-populated-outreach-banners-collapsed-privacy", shots, only)
            page.privacy.set_collapsed(False)
            # pre-flight
            from .widgets.preflight_dialog import PreflightDialog
            dlg = PreflightDialog(ctx, "whatsapp", 10, [str(extra["a1"]), str(extra["a2"])], True)
            dlg.show()
            settle(ctx)
            dlg.compute_now()
            dlg.adjustSize()
            pump(300)
            shots.append(grab(dlg, out / f"{t}-populated-outreach-preflight-dialog.png"))
            dlg.reject()
            flush()
            # already-outreached warning
            from .widgets.history_warning_dialog import HistoryWarningDialog
            ids = info["ids"][:16]
            plan = history_check.build_plan(repo, ids)
            if plan is not None:
                w = HistoryWarningDialog(ctx, plan, ids)
                w.show()
                pump(300)
                w.adjustSize()
                pump(200)
                shots.append(grab(w, out / f"{t}-populated-outreach-history-warning.png"))
                w.reject()
                flush()
            # schedules
            v = page.view("whatsapp")
            v.show_section("schedules")
            win.resize(1440, 1300)
            v.schedules.refresh()
            pump(200)
            sb = page.scroll_area.verticalScrollBar()
            sb.setValue(sb.maximum())
            _shot(win, ctx, out, f"{t}-populated-outreach-schedules", shots, only)
            sb.setValue(0)
            ed = v.schedules.open_editor(extra["sid"], run=False)
            ed.show()
            pump(300)
            ed.adjustSize()
            shots.append(grab(ed, out / f"{t}-populated-outreach-schedule-editor.png"))
            ed.kind.set_value("cron")
            ed._kind_changed()
            ed.cron_edit.setText("0 10 * * mon-fri")
            pump(200)
            ed.adjustSize()
            shots.append(grab(ed, out / f"{t}-populated-outreach-schedule-cron-preview.png"))
            ed.cron_edit.setText("61 * * * *")
            pump(100)
            shots.append(grab(ed, out / f"{t}-populated-outreach-schedule-cron-error.png"))
            ed.reject()
            flush()
            # dashboard compact + settings about
            win.resize(*SIZE)
            win.navigate("dashboard")
            pump(500)
            sb = win.pages["dashboard"].scroll_area.verticalScrollBar()
            sb.setValue(sb.maximum())
            _shot(win, ctx, out, f"{t}-populated-dashboard-messaging", shots, only)
            win.navigate("settings")
            win.pages["settings"].show_section("about")
            _shot(win, ctx, out, f"{t}-populated-settings-about-privacy", shots, only)
            win.pages["settings"].show_section("general")
            _shot(win, ctx, out, f"{t}-populated-settings-general-background", shots, only)
            _close(ctx, win, rt)
    finally:
        repo.close()
        tmp.cleanup()
    return shots
