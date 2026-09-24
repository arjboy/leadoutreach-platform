"""Offscreen UI tests for milestone F1 (projects: page, switcher, scoped pages, dialogs, wizard step)."""
import csv
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop  # noqa: E402

from leadgen.devtools import populate  # noqa: E402
from leadgen.ui import project_actions as pa, theme  # noqa: E402
from leadgen.ui.app import create_app  # noqa: E402
from leadgen.ui.context import AppContext  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    return create_app([])


def pump(ms=30):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        time.sleep(0.002)


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(20)
        if cond():
            return True
    raise AssertionError("condition not met in time")


def idle(ctx, timeout=10.0):
    wait_for(lambda: not ctx._workers, timeout)
    pump(40)


@pytest.fixture
def ctx(qapp, repo):
    c = AppContext(repo)
    c.toasts_seen = []
    c.toast = lambda msg, kind="info", **kw: c.toasts_seen.append(msg)   # capture instead of painting
    yield c
    c.wait_all(3000)
    theme.manager().set_mode("dark")


@pytest.fixture
def two(repo):
    a = repo.create_project("Restaurants", "Spice Route")
    b = repo.create_project("Dentists", "Smile Studio")
    populate(repo, 60, seed=1, project_id=a)
    populate(repo, 30, seed=2, project_id=b)
    with repo.db.transaction() as c:   # populate() numbers phones/urls from 0 in every call; keep projects disjoint
        c.execute("UPDATE leads SET phone_norm = '92' || substr(phone_norm, 3), place_url = place_url || 'b', "
                  "phone = '1' || phone WHERE project_id = ?", (b,))
    return a, b


@pytest.fixture
def win(qapp, ctx):
    from leadgen.ui.main_window import MainWindow

    w = MainWindow(ctx)
    w.resize(1300, 800)
    w.show()
    yield w
    w.close()
    ctx.wait_all(3000)


# ---------------------------------------------------------------------------
# context + switching
# ---------------------------------------------------------------------------
def test_context_active_project_signals_and_persistence(ctx, repo, two):
    a, b = two
    seen = []
    ctx.activeProjectChanged.connect(seen.append)
    changed = []
    ctx.leadsChanged.connect(lambda: changed.append(1))
    assert ctx.active_project_id is None and ctx.active_project() is None
    ctx.set_active_project(a)
    ctx.set_active_project(a)          # no-op: no duplicate signal
    ctx.set_active_project(b)
    ctx.set_active_project(None)
    assert seen == [a, b, None] and len(changed) == 3
    ctx.set_active_project(b)
    assert repo.get_active_project_id() == b        # persisted in settings
    assert AppContext(repo).active_project_id == b   # a new session sees it


def test_switching_project_refreshes_dashboard_and_leads(win, ctx, repo, two):
    a, b = two
    win.navigate("dashboard")
    idle(ctx)
    dash = win.pages["dashboard"]
    assert dash._data["total"] == 90 and dash._data["project_id"] is None
    win.navigate("leads")
    leads = win.pages["leads"]
    idle(ctx)
    assert leads.model.rowCount() == 90
    assert not leads.view.isColumnHidden(leads_col("project"))   # All projects shows the Project column
    assert "all projects" in leads.subtitle_label.text()

    ctx.set_active_project(a)                                     # no restart, no manual refresh
    idle(ctx)
    assert leads.model.rowCount() == 60 == repo.count_leads({"project_id": a})
    assert leads.view.isColumnHidden(leads_col("project"))
    assert "Restaurants" in leads.subtitle_label.text()
    assert all(leads.model.lead_at(i)["project_id"] == a for i in range(0, 60, 9))
    win.navigate("dashboard")
    idle(ctx)
    assert dash._data["total"] == 60 and dash._data["project_id"] == a
    assert dash.card_total.value.text() == "60"
    assert sum(n for _, n in dash._data["top_cities"]) <= 60
    assert "Restaurants" in dash.subtitle_label.text()

    ctx.set_active_project(b)
    idle(ctx)
    assert dash._data["total"] == 30
    ctx.set_active_project(None)
    idle(ctx)
    assert dash._data["total"] == 90
    win.navigate("leads")
    idle(ctx)
    assert leads.model.rowCount() == 90


def leads_col(key):
    from leadgen.ui.pages.leads_model import COL_INDEX

    return COL_INDEX[key]


def test_leads_filters_offer_only_active_project_values(win, ctx, repo, two):
    a, b = two
    repo.upsert_lead({"name": "Only Here", "phone": "9822000001", "city": "Zzzville", "niche": "Only"}, project_id=b)
    ctx.set_active_project(a)
    win.navigate("leads")
    idle(ctx)
    assert "Zzzville" not in win.pages["leads"].filters._distinct("city")
    ctx.set_active_project(b)
    idle(ctx)
    assert "Zzzville" in win.pages["leads"].filters._distinct("city")


def test_switcher_pill_and_menu(win, ctx, repo, two):
    a, b = two
    sw = win.topbar.project_switcher
    assert sw._name_text == "All projects"
    ctx.set_active_project(b)
    assert sw._name_text == "Dentists" and sw.dot._color == repo.get_project(b)["color"]
    sw._fill()
    titles = [x.text() for x in sw.menu.actions() if x.text()]
    assert titles == ["Restaurants", "Dentists", "All projects", "New project", "Manage projects"]
    next(x for x in sw.menu.actions() if x.text() == "Restaurants").trigger()
    assert ctx.active_project_id == a and sw._name_text == "Restaurants"
    next(x for x in sw.menu.actions() if x.text() == "All projects").trigger()
    assert ctx.active_project_id is None
    next(x for x in sw.menu.actions() if x.text() == "Manage projects").trigger()
    assert win.current_key == "projects"
    repo.archive_project(b)                       # archived projects leave the dropdown
    ctx.projects_changed()
    sw._fill()
    assert "Dentists" not in [x.text() for x in sw.menu.actions()]


def test_palette_has_project_commands(win, ctx, two):
    titles = [c.title for c in win.commands()]
    assert {"Switch project…", "New project…", "Go to Projects", "Switch to Restaurants"} <= set(titles)
    cmd = next(c for c in win.commands() if c.title == "Switch to Dentists")
    cmd.run()
    assert ctx.active_project_id == two[1]


def test_deleted_or_archived_active_project_falls_back_to_all(win, ctx, repo, two):
    a, b = two
    seen = []
    ctx.activeProjectChanged.connect(seen.append)
    win.navigate("leads")
    ctx.set_active_project(a)
    idle(ctx)
    assert win.pages["leads"].model.rowCount() == 60
    # delete the active project and move its leads
    assert pa.delete_project(ctx, win, a, choice=("move", b))
    idle(ctx)
    assert ctx.active_project_id is None and seen[-1] is None
    assert win.topbar.project_switcher._name_text == "All projects"
    assert win.pages["leads"].model.rowCount() == 90
    assert repo.count_leads({"project_id": b}) == 90
    assert any("Deleted Restaurants" in t and "moved to Dentists" in t for t in ctx.toasts_seen)
    # archive the active project
    ctx.set_active_project(b)
    pa.set_archived(ctx, b, True)
    assert ctx.active_project_id is None
    # deleted underneath the app (setting left dangling): still falls back cleanly
    c = repo.create_project("Ghost")
    repo.set_setting("active_project_id", str(c))
    ctx.projects_changed()
    assert ctx.active_project_id == c
    repo.delete_project(c)
    repo.set_setting("active_project_id", str(c))
    assert ctx.active_project_id is None
    repo.set_setting("active_project_id", "not-a-number")
    assert ctx.active_project_id is None


# ---------------------------------------------------------------------------
# Projects page + dialogs
# ---------------------------------------------------------------------------
def test_projects_page_cards_archive_and_open(win, ctx, repo, two):
    a, b = two
    repo.create_project("Old campaign")
    old = [p["id"] for p in repo.list_projects() if p["name"] == "Old campaign"][0]
    repo.archive_project(old)
    win.navigate("projects")
    page = win.pages["projects"]
    page.refresh(sync=True)
    names = [c.pr["name"] for c in page.cards]
    assert names == ["Restaurants", "Dentists"]           # archived hidden until toggled
    card = page.card_for("Restaurants")
    assert card.stats["lead_count"].value.text() == "60"
    assert card.pr["client"] == "Spice Route"
    page.archived_btn.setChecked(True)
    assert [c.pr["name"] for c in page.cards] == ["Restaurants", "Dentists", "Old campaign"]
    ctx.set_active_project(b)
    page.refresh(sync=True)
    assert page.card_for("Dentists").active and not page.card_for("Restaurants").active
    # clicking a card sets it active and opens its Leads
    page.card_for("Restaurants").open()
    assert ctx.active_project_id == a and win.current_key == "leads"
    # archive / unarchive via the page
    win.navigate("projects")
    page.archive(b, True)
    assert repo.get_project(b)["status"] == "archived"
    page.archive(b, False)
    assert repo.get_project(b)["status"] == "active"


def test_projects_page_empty_state_and_new_project(win, ctx, repo, monkeypatch):
    win.navigate("projects")
    page = win.pages["projects"]
    idle(ctx)
    assert page.views.currentWidget() is page.empty
    made = []

    def fake_run(parent, c, project=None):
        made.append(1)
        return c.repo.create_project("Cafes", "Bean There")
    monkeypatch.setattr("leadgen.ui.project_actions.ProjectDialog.run", staticmethod(fake_run))
    page.new_project()
    idle(ctx)
    assert made and ctx.active_project_id is not None
    assert page.views.currentWidget() is page.grid_host and [c.pr["name"] for c in page.cards] == ["Cafes"]


def test_project_dialog_shows_duplicate_error_and_edits(qapp, ctx, repo, two):
    from leadgen.ui.project_dialogs import ProjectDialog

    a, b = two
    d = ProjectDialog(None, ctx)
    assert not d.ok_btn.isEnabled()                      # name required
    d.name.setText("restaurants")                        # case-insensitive duplicate
    assert d.ok_btn.isEnabled()
    assert d.submit() is False
    assert not d.error.isHidden() and "already exists" in d.error.text()
    d.name.setText("Cafes")
    d.client.setText("Bean There")
    d.description.setPlainText("Coffee shops")
    d.palette.set_value("#EF4444")
    assert d.submit() and d.error.isHidden()
    got = repo.get_project(d.result_id)
    assert (got["name"], got["client"], got["description"], got["color"]) == ("Cafes", "Bean There", "Coffee shops",
                                                                             "#EF4444")
    e = ProjectDialog(None, ctx, repo.get_project(a))
    e.name.setText("Dentists")                            # editing into a duplicate is rejected too
    assert e.submit() is False and "already exists" in e.error.text()
    e.name.setText("Restaurants and cafes")
    assert e.submit()
    assert repo.get_project(a)["name"] == "Restaurants and cafes"


def test_delete_dialog_options(qapp, ctx, repo, two):
    from leadgen.ui.project_dialogs import DeleteProjectDialog

    a, b = two
    d = DeleteProjectDialog(None, ctx, repo.get_project(a))
    assert d.choice() == ("move", b)                      # default: keep the leads
    d.delete_radio.setChecked(True)
    assert d.choice() == ("delete", None)
    assert pa.delete_project(ctx, None, a, choice=("delete", None))
    idle(ctx)
    assert repo.get_project(a) is None and repo.count_leads() == 30
    only = DeleteProjectDialog(None, ctx, repo.get_project(b))
    assert only.move_radio.isHidden() and only.choice() == ("delete", None)   # nowhere to move them


# ---------------------------------------------------------------------------
# move / copy / import / export / search
# ---------------------------------------------------------------------------
def test_move_and_copy_toasts(win, ctx, repo, two):
    a, b = two
    win.navigate("leads")
    page = win.pages["leads"]
    ctx.set_active_project(a)
    idle(ctx)
    ids = page.model.ids[:12]
    page.model.set_checked(ids)
    page.transfer(page.model.checked_ids(), b)
    idle(ctx)
    assert ctx.toasts_seen[-1] == "Moved 12 to Dentists"
    assert repo.count_leads({"project_id": a}) == 48 and repo.count_leads({"project_id": b}) == 42
    assert page.model.rowCount() == 48                       # moved leads left this view
    # a lead that already exists in the destination is merged
    lead = repo.query_leads({"project_id": a}, limit=1)[0]
    repo.upsert_lead({"name": lead["name"], "phone": lead["phone"], "city": lead["city"]}, project_id=b)
    others = [r["id"] for r in repo.query_leads({"project_id": a}, limit=2)]
    page.transfer(others, b)
    idle(ctx)
    assert ctx.toasts_seen[-1] == "Moved 1, 1 merged into existing leads"
    # copy keeps the originals
    ids = [r["id"] for r in repo.query_leads({"project_id": a}, limit=5)]
    n_a = repo.count_leads({"project_id": a})
    page.transfer(ids, b, copy=True)
    idle(ctx)
    assert ctx.toasts_seen[-1] == "Copied 5 to Dentists"
    assert repo.count_leads({"project_id": a}) == n_a


def test_move_toast_wording():
    assert pa.describe_move({"moved": 12, "merged": 3, "unchanged": 0, "missing": 0}, "X") == \
        "Moved 12, 3 merged into existing leads"
    assert pa.describe_move({"moved": 4, "merged": 0, "unchanged": 2, "missing": 0}, "X") == "Moved 4, 2 already in X"
    assert pa.describe_copy({"copied": 3, "duplicates": 2}, "X") == "Copied 3 to X, 2 already there"


def test_bulk_bar_has_project_actions_and_dialog(win, ctx, repo, two, monkeypatch):
    a, b = two
    win.navigate("leads")
    page = win.pages["leads"]
    idle(ctx)
    page.model.set_checked(page.model.ids[:3])
    assert any(t == "Project" for _b, t in page.bulk._labelled)
    seen = {}

    def fake_ask(parent, c, title, body="", confirm_text="Choose", **kw):
        seen.update(title=title, exclude=kw.get("exclude"), confirm=confirm_text)
        return True, b
    monkeypatch.setattr("leadgen.ui.pages.leads.ProjectPickerDialog.ask", staticmethod(fake_ask))
    ctx.set_active_project(a)
    idle(ctx)
    page.model.set_checked(page.model.ids[:3])
    page.bulk_move_dialog()
    idle(ctx)
    assert seen == {"title": "Move to project", "exclude": [a], "confirm": "Move"}     # current project is not offered
    assert ctx.toasts_seen[-1] == "Moved 3 to Dentists"
    page.model.set_checked(page.model.ids[:2])
    page.bulk_copy_dialog()
    idle(ctx)
    assert ctx.toasts_seen[-1] == "Copied 2 to Dentists"


def test_import_targets_chosen_project(win, ctx, repo, two, tmp_path):
    a, b = two
    src = tmp_path / "in.csv"
    src.write_text("name,phone,city\nAlpha Zzq,9811100001,Pune\nBeta Zzq,9811100002,Pune\n", encoding="utf-8")
    win.navigate("leads")
    page = win.pages["leads"]
    ctx.set_active_project(a)
    idle(ctx)
    page.import_file(str(src), project_id=b)                 # explicit choice beats the active project
    idle(ctx)
    assert repo.count_leads({"project_id": b, "text": "Zzq"}) == 2
    assert repo.count_leads({"project_id": a, "text": "Zzq"}) == 0
    assert any("Imported 2 leads into Dentists" in t for t in ctx.toasts_seen)
    src2 = tmp_path / "in2.csv"
    src2.write_text("name,phone,city\nGamma Zzq,9811100003,Pune\n", encoding="utf-8")
    page.import_file(str(src2))                              # default: the active project
    idle(ctx)
    assert repo.count_leads({"project_id": a, "text": "Gamma"}) == 1


def test_import_dialog_asks_for_project(win, ctx, repo, two, tmp_path, monkeypatch):
    a, b = two
    src = tmp_path / "x.csv"
    src.write_text("name,phone,city\nDelta Zzq,9811100009,Pune\n", encoding="utf-8")
    monkeypatch.setattr("leadgen.ui.pages.leads.QFileDialog.getOpenFileName", lambda *a, **k: (str(src), ""))
    asked = {}

    def fake_ask(parent, c, title, body="", confirm_text="Choose", **kw):
        asked.update(title=title, pre=kw.get("preselect"))
        return True, b
    monkeypatch.setattr("leadgen.ui.pages.leads.ProjectPickerDialog.ask", staticmethod(fake_ask))
    ctx.set_active_project(a)
    win.navigate("leads")
    win.pages["leads"].import_dialog()
    idle(ctx)
    assert asked == {"title": "Import into which project?", "pre": a}
    assert repo.count_leads({"project_id": b, "text": "Delta"}) == 1


def test_export_respects_project_and_has_project_column(win, ctx, repo, two, tmp_path):
    a, b = two
    win.navigate("leads")
    page = win.pages["leads"]
    ctx.set_active_project(b)
    idle(ctx)
    out = tmp_path / "b.csv"
    page.export_to(str(out), page.current_filters(), None)
    idle(ctx)
    with open(out, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 30 and {r["project"] for r in rows} == {"Dentists"}
    assert "project" in rows[0]
    # selected-lead export carries the project name too
    sel = tmp_path / "sel.csv"
    page.export_to(str(sel), None, page.model.ids[:4])
    idle(ctx)
    with open(sel, encoding="utf-8-sig", newline="") as fh:
        assert {r["project"] for r in csv.DictReader(fh)} == {"Dentists"}
    ctx.set_active_project(None)
    idle(ctx)
    allp = tmp_path / "all.csv"
    page.export_to(str(allp), page.current_filters(), None)
    idle(ctx)
    with open(allp, encoding="utf-8-sig", newline="") as fh:
        assert {r["project"] for r in csv.DictReader(fh)} == {"Restaurants", "Dentists"}


class ProjectScraper:
    """Honours the project_id ScrapeWorker passes to the scraper constructor (like MapsScraper)."""

    def __init__(self, repo, *, on_log=None, on_progress=None, on_lead=None, **kw):
        self.repo, self.on_lead, self.kw = repo, on_lead, kw
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()

    def pause(self):
        pass

    def resume(self):
        pass

    def run(self, niches, cities, **opts):
        pid = self.kw.get("project_id")
        lid, new = self.repo.upsert_lead({"name": "Fake Dental", "phone": "9876543210", "city": cities[0],
                                          "niche": niches[0]}, project_id=pid)
        self.repo.start_search(niches[0], cities[0], project_id=pid)
        self.on_lead(lid, "Fake Dental", new)
        return {"queries": 1, "found": 1, "new": 1, "duplicates": 0, "skipped": 0, "cancelled": False, "error": None}


def test_search_saves_into_selected_or_active_project(win, ctx, repo, two):
    a, b = two
    win.navigate("search")
    page = win.pages["search"]
    assert page.target.project_id in (a, b)                   # All projects: falls back to a real project
    ctx.set_active_project(b)
    assert page.target.project_id == b and page.target_hint.text() == "New leads are saved here."
    page.niches.add("Dentist")
    page.cities.add("Pune")
    assert page.start(scraper_factory=ProjectScraper)
    wait_for(lambda: page.worker is None)
    pump(60)
    lead = repo.query_leads({"text": "Fake Dental"})[0]
    assert lead["project_id"] == b and lead["project_name"] == "Dentists"
    assert [s["project_id"] for s in repo.list_searches(5)] == [b]
    assert ctx.setting("search.project_id") == str(b)
    # the selector overrides the active project for this search
    page.target.set_project(a, emit=True)
    page.cities.set_tags(["Jaipur"])
    assert page.start(scraper_factory=ProjectScraper)
    wait_for(lambda: page.worker is None)
    pump(60)
    assert repo.count_leads({"project_id": a, "text": "Fake Dental"}) == 1
    assert repo.count_leads({"project_id": b, "text": "Fake Dental"}) == 1
    assert ctx.active_project_id == b                         # searching elsewhere doesn't switch the app


def test_search_prompts_to_create_a_project_when_none_exist(win, ctx, repo, monkeypatch):
    win.navigate("search")
    page = win.pages["search"]
    assert page.target.project_id is None and "No project yet" in page.target_hint.text()
    page.niches.add("Dentist")
    page.cities.add("Pune")
    asked = []

    def fake_new(c, parent=None, activate=True):
        asked.append(activate)
        pid = c.repo.create_project("Dental")
        c.projects_changed()
        c.set_active_project(pid)
        return pid
    monkeypatch.setattr("leadgen.ui.pages.search.pa.new_project", fake_new)
    assert page.start(scraper_factory=ProjectScraper)
    wait_for(lambda: page.worker is None)
    pump(60)
    assert asked == [True]
    assert repo.query_leads({"text": "Fake Dental"})[0]["project_name"] == "Dental"
    # cancelling the prompt cancels the search
    repo.delete_project(repo.get_active_project_id(), delete_leads=True)
    ctx.projects_changed()
    page.target.set_project(None)
    monkeypatch.setattr("leadgen.ui.pages.search.pa.new_project", lambda *a, **k: None)
    assert page.start(scraper_factory=ProjectScraper) is False and page.worker is None


def test_search_worker_passes_project_id(qapp, repo):
    from leadgen.workers import ScrapeWorker

    got = {}

    class Spy(ProjectScraper):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            got.update(k)

        def run(self, niches, cities, **opts):
            return {"cancelled": False}
    pid = repo.create_project("P")
    w = ScrapeWorker(repo, ["a"], ["b"], scraper_factory=Spy, project_id=pid)
    w.start()
    assert w.wait(3000)
    assert got["project_id"] == pid


# ---------------------------------------------------------------------------
# drawer, wizard, settings
# ---------------------------------------------------------------------------
def test_lead_drawer_shows_project_chip(win, ctx, repo, two):
    a, b = two
    win.navigate("leads")
    page = win.pages["leads"]
    idle(ctx)
    d = page.open_detail(page.model.ids[0])
    assert d.project_chip is not None
    lead = repo.get_lead(page.model.ids[0])
    assert d.project_chip.text() == repo.get_project(lead["project_id"])["name"]


def test_wizard_creates_first_project_and_saves_sender_keys(qapp, ctx, repo):
    from leadgen.ui.pages.wizard import DEFAULT_PROJECT, STEPS, Wizard

    assert repo.count_leads() == 0 and repo.list_projects(include_archived=True) == []   # fresh install: empty
    w = Wizard(ctx)
    assert "First project" in STEPS and len(STEPS) == 7
    w.name.setText("Asha Rao")
    w.signature.setPlainText("Regards, Asha")
    w._show(3)
    assert w.project_name.text() == DEFAULT_PROJECT and w.next_btn.isEnabled()
    w.project_name.setText("")
    assert not w.next_btn.isEnabled()                          # a name is required
    w.project_name.setText("Restaurants for Spice Route")
    w.project_client.setText("Spice Route Group")
    done = []
    w.done.connect(lambda: done.append(1))
    w.finish()
    assert done
    projects = repo.list_projects()
    assert len(projects) == 1 and projects[0]["name"] == "Restaurants for Spice Route"
    assert projects[0]["client"] == "Spice Route Group"
    assert repo.get_active_project_id() == projects[0]["id"] and repo.count_leads() == 0
    assert repo.get_setting("my_name") == "Asha Rao" and repo.get_setting("my_signature") == "Regards, Asha"
    assert repo.get_setting("first_run_done") == "1"


def test_wizard_keeps_existing_sender_keys_and_default_project(qapp, ctx, repo):
    from leadgen.ui.pages.wizard import Wizard

    repo.set_setting("my_name", "Custom Name")
    w = Wizard(ctx)
    w.name.setText("Someone Else")
    w.finish()
    assert repo.get_setting("my_name") == "Custom Name"       # never overwritten
    assert [p["name"] for p in repo.list_projects()] == ["My first project"]
    # re-running with a name that already exists reuses that project instead of failing
    w2 = Wizard(ctx)
    w2.name.setText("Someone Else")
    w2.finish()
    assert len(repo.list_projects()) == 1


def test_advanced_legacy_import_destination_choices(qapp, ctx, repo, two):
    from leadgen.ui.pages.settings import AdvancedSection

    sec = AdvancedSection(ctx)
    labels = [sec.dest.itemText(i) for i in range(sec.dest.count())]
    assert labels == ["Legacy import (new project)", "Restaurants", "Dentists"]
    assert sec.dest.currentData() is None                      # default creates "Legacy import"
    repo.create_project("Third")
    ctx.projects_changed()
    assert sec.dest.count() == 4


def test_project_chip_and_palette_widgets(qapp):
    from leadgen.ui.widgets.project import ColorPalette, ProjectChip
    from leadgen.db.migrations import PROJECT_PALETTE

    chip = ProjectChip("Restaurants", "#6366F1")
    assert chip.sizeHint().width() > 60 and chip.text() == "Restaurants"
    chip.set("Everything", None)
    assert chip.color() is None
    pal = ColorPalette(value=PROJECT_PALETTE[2])
    assert pal.value() == PROJECT_PALETTE[2]
    got = []
    pal.changed.connect(got.append)
    pal.set_value(PROJECT_PALETTE[4])
    assert pal.value() == PROJECT_PALETTE[4]
