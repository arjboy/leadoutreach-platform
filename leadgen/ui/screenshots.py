"""Dev-only: render every page offscreen to PNGs (both themes, populated + empty DB).

    python -m leadgen --screenshot-dir docs/screens
"""
from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop, QPoint
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QApplication, QWidget

from . import theme

SIZE = (1440, 900)


def pump(ms: int = 150) -> None:
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.005)


def settle(ctx, timeout: float = 20.0) -> None:
    """Process events until all background workers are finished."""
    end = time.monotonic() + timeout
    pump(80)
    while ctx._workers and time.monotonic() < end:
        pump(40)
    pump(350)  # let animations finish


def grab(w: QWidget, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    w.grab().save(str(path))
    return path


class _DemoScraper:
    """Pretends to be mid-run: emits progress/log/leads for existing rows, then waits for cancel."""

    def __init__(self, repo, *, on_log=None, on_progress=None, on_lead=None, **_):
        self.repo, self.on_log, self.on_progress, self.on_lead = repo, on_log, on_progress, on_lead
        self._stop = threading.Event()

    def cancel(self):
        self._stop.set()

    def pause(self):
        pass

    def resume(self):
        pass

    def run(self, niches, cities, **_):
        ids = [r["id"] for r in self.repo.query_leads(None, "created_at", "desc", 9, 0)]
        self.on_log("Opening Chrome (headless)")
        self.on_log(f"Query 1/4: {niches[0]} in {cities[0]}")
        self.on_log("38 places found in results")
        for i, lid in enumerate(ids):
            lead = self.repo.get_lead(lid)
            self.on_lead(lid, lead["name"], i % 4 != 3)
        self.on_log(f"Query 2/4: {niches[0]} in {cities[-1]}")
        self.on_progress(23, 38, f"Query 2/4: {niches[0]} in {cities[-1]} - place 23/38")
        self._stop.wait(30)
        return {"queries": 2, "found": len(ids), "new": 7, "duplicates": 2, "skipped": 1, "cancelled": True,
                "error": None}


def _shoot_main(ctx, win, out: Path, tag: str, populated: bool) -> list[Path]:
    shots: list[Path] = []
    win.resize(*SIZE)
    win.show()
    for key in ("dashboard", "projects", "search", "leads", "settings"):
        win.navigate(key)
        settle(ctx)
        shots.append(grab(win, out / f"{tag}-{key}.png"))
    if populated:
        leads = win.pages["leads"]
        first = leads.model.ids[0] if leads.model.ids else None
        if first is not None:
            win.navigate("leads")
            leads.open_detail(first)
            win.drawer._anim.setDuration(1)
            settle(ctx)
            shots.append(grab(win, out / f"{tag}-leads-drawer.png"))
            win.drawer.close_drawer()
            settle(ctx)
            leads.model.set_checked(leads.model.ids[1:4])
            settle(ctx)
            shots.append(grab(win, out / f"{tag}-leads-bulk.png"))
            leads.model.clear_checked()
            leads.filters.score.set_value(["High"])
            settle(ctx)
            shots.append(grab(win, out / f"{tag}-leads-filtered.png"))
            leads.clear_filters()
            settle(ctx)
        # live search
        sp = win.pages["search"]
        win.navigate("search")
        sp.niches.set_tags(["Dentist", "Physiotherapist"])
        sp.cities.set_tags(["Pune", "Jaipur"])
        sp.start(scraper_factory=_DemoScraper)
        pump(900)
        sp.toggle_log()
        settle_until = time.monotonic() + 3
        while time.monotonic() < settle_until and sp.feed.count() < 5:
            pump(50)
        pump(500)
        shots.append(grab(win, out / f"{tag}-search-running.png"))
        sp.cancel()
        settle(ctx)
        if sp.worker is not None:
            sp.worker.wait(3000)
        pump(300)
        sp.toggle_log()
        for t in list(win.toasts.toasts):
            t.dismiss()
        pump(300)
    # minimum-ish window: layouts must still fit without clipping
    win.resize(1100, 720)
    for key in ("dashboard", "leads"):
        win.navigate(key)
        settle(ctx)
        shots.append(grab(win, out / f"{tag}-{key}-1100px.png"))
    win.resize(*SIZE)
    settle(ctx)
    st = win.pages["settings"]
    win.navigate("settings")
    for sec in ("scoring", "compliance", "data", "about"):
        st.show_section(sec)
        settle(ctx)
        shots.append(grab(win, out / f"{tag}-settings-{sec}.png"))
    st.show_section("general")
    win.navigate("dashboard")
    settle(ctx)
    win.open_palette()
    win.palette.input.setText("lea")
    pump(200)
    shots.append(grab(win, out / f"{tag}-palette.png"))
    win.palette.hide()
    ctx.toast("Exported 5,166 leads to leads-20260924.csv", "success", action=("Show file", lambda: None),
              timeout=60000)
    pump(400)
    shots.append(grab(win, out / f"{tag}-toast.png"))
    for t in list(win.toasts.toasts):
        t.dismiss()
    pump(300)
    return shots


def grab_over(win: QWidget, overlay: QWidget, path: Path) -> Path:
    """Main window grab with a separate top-level overlay (dialog / menu) composited at its screen position."""
    pump(200)
    base = win.grab()
    off = overlay.mapToGlobal(QPoint(0, 0)) - win.mapToGlobal(QPoint(0, 0))
    p = QPainter(base)
    p.drawPixmap(off, overlay.grab())
    p.end()
    path.parent.mkdir(parents=True, exist_ok=True)
    base.save(str(path))
    return path


def seed_projects(repo) -> dict[str, int]:
    """Four sample projects (one archived) with leads spread across them. Returns name -> id."""
    from ..devtools import populate

    ids = {
        "Restaurants": repo.create_project(
            "Restaurants for Spice Route", "Spice Route Group",
            "Independent restaurants and cafes in Pune, Mumbai and Goa that could use online ordering."),
        "Dental": repo.create_project("Dental clinics", "Smile Studio",
                                      "Clinics with no website or a Google rating under four."),
        "Fitness": repo.create_project("Gyms and yoga studios", "FitHub", "Boutique fitness studios in big cities."),
        "Photographers": repo.create_project("Wedding photographers", "Lumen Weddings",
                                             "Spring campaign, wrapped up in March."),
    }
    populate(repo, 1400, seed=7, project_id=ids["Restaurants"])
    populate(repo, 620, seed=8, project_id=ids["Dental"])
    populate(repo, 310, seed=9, project_id=ids["Fitness"])
    populate(repo, 140, seed=10, project_id=ids["Photographers"], days=200)
    with repo.db.transaction() as c:
        for key, niche in (("Restaurants", "Restaurant"), ("Dental", "Dentist"), ("Fitness", "Gym"),
                           ("Photographers", "Photographer")):
            c.execute("UPDATE leads SET niche = ? WHERE project_id = ?", (niche, ids[key]))
    repo.archive_project(ids["Photographers"])
    repo.set_active_project_id(ids["Restaurants"])
    return ids


def _shoot_projects(ctx, win, out: Path, mode: str, ids: dict[str, int]) -> list[Path]:
    from .project_dialogs import ProjectDialog, ProjectPickerDialog

    shots: list[Path] = []
    win.resize(*SIZE)
    win.show()
    ctx.set_active_project(ids["Restaurants"])
    win.navigate("projects")
    win.pages["projects"].archived_btn.setChecked(True)
    settle(ctx)
    shots.append(grab(win, out / f"{mode}-projects-grid.png"))
    win.navigate("dashboard")
    settle(ctx)
    shots.append(grab(win, out / f"{mode}-projects-dashboard.png"))
    win.navigate("leads")
    settle(ctx)
    shots.append(grab(win, out / f"{mode}-projects-leads.png"))
    win.navigate("search")
    settle(ctx)
    shots.append(grab(win, out / f"{mode}-projects-search.png"))
    # switcher dropdown
    sw = win.topbar.project_switcher
    sw.open_menu()
    pump(250)
    shots.append(grab_over(win, sw.menu, out / f"{mode}-projects-switcher.png"))
    sw.menu.hide()
    # all projects + project column + drawer with the project chip
    ctx.set_active_project(None)
    win.navigate("leads")
    settle(ctx)
    shots.append(grab(win, out / f"{mode}-projects-leads-all.png"))
    leads = win.pages["leads"]
    leads.model.set_checked(leads.model.ids[1:5])
    settle(ctx)
    shots.append(grab(win, out / f"{mode}-projects-leads-bulk.png"))
    dlg = ProjectPickerDialog(win, ctx, "Move to project",
                              "4 leads will move. Leads that already exist in the destination are merged into "
                              "the existing ones.", "Move", exclude=[])
    dlg.choose(ids["Dental"])
    dlg.show()
    shots.append(grab_over(win, dlg, out / f"{mode}-projects-move-dialog.png"))
    dlg.close()
    leads.model.clear_checked()
    if leads.model.ids:
        leads.open_detail(leads.model.ids[0])
        win.drawer._anim.setDuration(1)
        settle(ctx)
        shots.append(grab(win, out / f"{mode}-projects-drawer.png"))
        win.drawer.close_drawer()
        settle(ctx)
    # new project dialog with the duplicate-name error
    nd = ProjectDialog(win, ctx)
    nd.name.setText("Dental clinics")
    nd.client.setText("Smile Studio")
    nd.description.setPlainText("Clinics with no website.")
    nd.submit()
    nd.show()
    shots.append(grab_over(win, nd, out / f"{mode}-projects-new-dialog.png"))
    nd.close()
    ctx.set_active_project(ids["Restaurants"])
    settle(ctx)
    return shots


def _shoot_activation(wctx, out: Path, mode: str) -> list[Path]:
    """Activation as wizard step 0 (empty, typing, invalid, error, loading, success) and as the full-window lock screen."""
    from .app import LicenseBackend
    from .main_window import LockedWindow
    from .pages import activation as act
    from .pages.activation import ActivationResult
    from .pages.wizard import Wizard

    good = "LGEN-ABCD-EFGH-JKMN-PQRS-MM2K"           # a well-formed key (valid checksum) that no server knows

    class Demo:
        def validate(self, text):
            return LicenseBackend().validate(text)

        def activate(self, key, share):
            return ActivationResult(False, "network")

        recheck = activate

    shots: list[Path] = []
    old_delay = act.SUCCESS_DELAY_MS
    act.SUCCESS_DELAY_MS = 10 ** 8                       # stay on the success screen for the picture
    wiz = Wizard(wctx, backend=Demo(), gate=("not_activated", ""))
    wiz.resize(1100, 700)
    wiz.show()
    page = wiz.act_page

    def snap(name: str) -> None:
        pump(120)
        shots.append(grab(wiz, out / f"{mode}-activation-{name}.png"))

    snap("empty")
    page.key.setText("lgen abcd efgh")
    snap("typing")
    page.key.setText(good[:-1] + ("0" if good[-1] != "0" else "1"))
    snap("invalid")
    page.key.setText(good)
    page.usage.more.setChecked(True)
    snap("valid-whats-shared")
    page.usage.more.setChecked(False)
    page.show_error("key_already_used")
    snap("error-used")
    page.show_error("network")
    snap("error-network")
    page._busy = True
    page.activate_btn.setText("Activating…")
    page._set_status("Contacting the license server…", None, busy=True)
    page._sync()
    snap("loading")
    page._busy = False
    page._finished(page._token, ActivationResult(True, "ok", "", "year", 364.0))
    snap("success")
    wiz.close()
    wiz.deleteLater()
    pump(100)
    for code, msg in (("expired", ""), ("revoked", ""), ("offline_expired", ""), ("integrity", "")):
        lock = LockedWindow(wctx, Demo(), code, msg)
        lock.resize(1100, 700)
        lock.show()
        pump(150)
        shots.append(grab(lock, out / f"{mode}-activation-lockout-{code}.png"))
        lock.close()
        lock.deleteLater()
        pump(100)
    act.SUCCESS_DELAY_MS = old_delay
    return shots


def run(out_dir: str) -> list[Path]:
    from ..db.repo import Repo
    from .app import create_app
    from .context import AppContext
    from .main_window import MainWindow
    from .pages.wizard import Wizard

    create_app()
    out = Path(out_dir)
    shots: list[Path] = []
    tm = theme.manager()
    repo = Repo()
    populated = repo.count_leads() > 0
    repo.set_setting("first_run_done", "1")
    if not repo.get_setting("user_name"):
        repo.set_setting("user_name", "Arth Sharma")
    tmp = tempfile.TemporaryDirectory(prefix="leadgen-shots-")
    empty_repo = Repo(Path(tmp.name) / "leadgen.db")
    empty_repo.set_setting("first_run_done", "1")
    empty_repo.set_setting("user_name", "Arth Sharma")
    proj_repo = Repo(Path(tmp.name) / "projects.db")
    proj_repo.set_setting("first_run_done", "1")
    proj_repo.set_setting("user_name", "Arth Sharma")
    proj_ids = seed_projects(proj_repo)
    try:
        for mode in ("dark", "light"):
            tm.set_mode(mode)
            for tag, r, pop in ((f"{mode}-populated", repo, True), (f"{mode}-empty", empty_repo, False)):
                if tag.endswith("populated") and not populated:
                    continue
                r.set_setting("ui.last_page", "dashboard")
                r.set_setting("theme", mode)
                ctx = AppContext(r)
                win = MainWindow(ctx)
                shots += _shoot_main(ctx, win, out, tag, pop)
                ctx.wait_all(3000)
                win.close()
                win.deleteLater()
                pump(100)
            proj_repo.set_setting("theme", mode)
            pctx = AppContext(proj_repo)
            pwin = MainWindow(pctx)
            shots += _shoot_projects(pctx, pwin, out, mode, proj_ids)
            pctx.wait_all(3000)
            pwin.close()
            pwin.deleteLater()
            pump(100)
            wctx = AppContext(empty_repo)
            shots += _shoot_activation(wctx, out, mode)
            # first-run wizard
            wiz = Wizard(wctx)
            wiz.resize(1100, 700)
            wiz.show()
            for i, name in ((0, "welcome"), (1, "name"), (3, "project"), (4, "theme"), (5, "chrome"), (6, "done")):
                if i == 1:
                    wiz.name.setText("Arth Sharma")
                wiz._show(i)
                settle(wctx)
                shots.append(grab(wiz, out / f"{mode}-wizard-{name}.png"))
            wiz.close()
            wiz.deleteLater()
            pump(100)
    finally:
        proj_repo.close()
        empty_repo.close()
        repo.close()
        tmp.cleanup()
    QApplication.processEvents()
    return shots


if __name__ == "__main__":
    import sys

    for p in run(sys.argv[1] if len(sys.argv) > 1 else "docs/screens"):
        print(p)
