"""Offscreen UI tests for milestone C (theme, registry, leads model, wizard, bulk actions, threading)."""
import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402

from leadgen.devtools import populate  # noqa: E402
from leadgen.ui import icons, registry, theme  # noqa: E402
from leadgen.ui.app import build, create_app  # noqa: E402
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
    pump(30)


@pytest.fixture
def ctx(qapp, repo):
    c = AppContext(repo)
    yield c
    c.wait_all(3000)


# ---------------------------------------------------------------------------
# theme + icons
# ---------------------------------------------------------------------------
def test_theme_tokens_complete(qapp):
    assert set(theme.PALETTES) == {"dark", "light"}
    for name, pal in theme.PALETTES.items():
        assert set(pal) == theme.REQUIRED_KEYS, name
        for key, val in pal.items():
            assert QColor(val).isValid(), (name, key, val)
    for roles in (theme.SCORE_ROLE, theme.PIPELINE_ROLE, theme.STATUS_ROLE):
        for role in roles.values():
            assert role in theme.REQUIRED_KEYS
            assert theme.soft_role(role) in theme.REQUIRED_KEYS
            assert theme.fg_role(role) in theme.REQUIRED_KEYS
    assert sorted(theme.SPACE.values()) == [4, 8, 12, 16, 24, 32]
    assert {8, 10, 12} <= set(theme.RADIUS.values())
    assert set(theme.SHADOW["dark"]) == set(theme.SHADOW["light"]) == {"sm", "md", "lg"}
    assert {"display", "h1", "h2", "h3", "body", "small", "caption"} <= set(theme.TYPE)
    # exactly one accent colour shared by both themes
    assert theme.PALETTES["dark"]["accent"] == theme.PALETTES["light"]["accent"] == theme.ACCENT


def test_qss_builds_and_theme_switches(qapp):
    for name in ("dark", "light"):
        qss = theme.build_qss(name)
        assert theme.PALETTES[name]["bg"] in qss and "QPushButton" in qss
        assert "{p[" not in qss
    tm = theme.manager()
    seen = []
    tm.changed.connect(seen.append)
    tm.set_mode("light")
    assert tm.effective == "light" and qapp.styleSheet() == theme.build_qss("light")
    tm.set_mode("dark")
    assert tm.effective == "dark"
    tm.set_mode("system")
    assert tm.effective in ("dark", "light")
    assert seen[:2] == ["light", "dark"]


def test_bundled_font_is_used(qapp):
    assert theme.font_family() in ("Inter", "Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI")
    if theme.FONT_DIR.joinpath("Inter-Regular.ttf").exists():
        assert theme.font_family() == "Inter"


def test_every_icon_renders(qapp):
    for name in icons.PATHS:
        pm = icons.pixmap(name, "#ff0000", 16)
        img = pm.toImage()
        assert any(img.pixelColor(x, y).alpha() > 0 for x in range(img.width()) for y in range(img.height())), name


# ---------------------------------------------------------------------------
# registry + shell
# ---------------------------------------------------------------------------
def test_page_registry_and_planned_placeholders(qapp, ctx):
    from PySide6.QtWidgets import QLabel

    from leadgen.ui.main_window import MainWindow

    # F2 registers the real Outreach/Campaigns pages; unregister them here to exercise the "Soon" placeholders
    registry.load_extensions()          # import the F2 modules first so MainWindow does not re-register them
    saved_pages = dict(registry._pages)
    registry.unregister_page("outreach")
    registry.unregister_page("campaigns")
    keys = [p.key for p in registry.pages()]
    assert "outreach" in keys and "campaigns" in keys
    assert registry.page("outreach") is None or not registry.page("outreach").available
    win = MainWindow(ctx)
    try:
        nav = win.sidebar.buttons()
        assert {"dashboard", "projects", "search", "leads", "settings"} <= set(nav)
        assert not nav["outreach"].isEnabled() and not nav["campaigns"].isEnabled()
        assert win.navigate("outreach") is False
        assert win.shortcut_keys()[:4] == ["dashboard", "projects", "search", "leads"]
        win._nav_index(4)
        assert win.current_key == "leads"
    finally:
        win.close()
    # a later milestone registers outreach without touching the shell
    registry.register_page("outreach", "Outreach", "send", lambda c: QLabel("outreach page"))
    try:
        win = MainWindow(ctx)
        assert win.sidebar.buttons()["outreach"].isEnabled()
        assert win.navigate("outreach") is True
        assert isinstance(win.current_page(), QLabel)
        win.close()
    finally:
        registry._pages.clear()
        registry._pages.update(saved_pages)


def test_settings_section_registry(qapp, ctx):
    from PySide6.QtWidgets import QLabel

    from leadgen.ui.pages.settings import SettingsPage

    saved_wa = registry._sections.get("whatsapp")
    registry.register_settings_section("whatsapp", "WhatsApp", "message", lambda c: QLabel("wa"))
    try:
        page = SettingsPage(ctx)
        assert isinstance(page.section("whatsapp"), QLabel)
        assert page.section("email") is not None  # placeholder for the email milestone
        page.show_section("scoring")
        assert ctx.setting("ui.settings_section") == "scoring"
    finally:
        registry._sections.pop("whatsapp", None)
        if saved_wa is not None:
            registry._sections["whatsapp"] = saved_wa


def test_window_state_persists(qapp, ctx):
    from leadgen.ui.main_window import MainWindow

    win = MainWindow(ctx)
    win.resize(1234, 777)
    win.navigate("search")
    win.set_theme_mode("light")
    win.sidebar.set_collapsed(True, animate=False)
    win.close()
    assert ctx.setting("ui.last_page") == "search"
    assert ctx.setting("theme") == "light"
    assert ctx.setting("ui.sidebar_collapsed") == "1"
    assert ctx.setting("ui.geometry")
    win2 = MainWindow(ctx)
    assert win2.current_key == "search" and win2.sidebar.is_collapsed()
    win2.close()
    theme.manager().set_mode("dark")


def test_command_palette_navigates(qapp, ctx):
    from leadgen.ui.main_window import MainWindow
    from leadgen.ui.widgets import fuzzy_score

    assert fuzzy_score("lea", "Go to Leads") > fuzzy_score("lea", "Show leads without a website")
    assert fuzzy_score("zzz", "Go to Leads") is None
    win = MainWindow(ctx)
    win.navigate("dashboard")
    win.open_palette()
    win.palette.input.setText("go to leads")
    assert win.palette.visible_titles()[0] == "Go to Leads"
    win.palette._run_item(win.palette.list.item(0))
    assert win.current_key == "leads"
    win.close()


# ---------------------------------------------------------------------------
# leads model
# ---------------------------------------------------------------------------
def test_leads_model_paging_sort_filter(qapp, ctx, repo):
    from leadgen.ui.pages.leads_model import COL_INDEX, PAGE_SIZE, LeadsModel

    populate(repo, 1000)
    m = LeadsModel(ctx)
    m.refresh(sync=True)
    assert m.rowCount() == 1000 == repo.count_leads()
    assert m.cached_pages() == 0  # nothing fetched until the view asks
    m.data(m.index(0, COL_INDEX["name"]))
    assert m.cached_pages() == 1 and m.page_fetches == 1
    m.data(m.index(PAGE_SIZE - 1, COL_INDEX["name"]))
    assert m.page_fetches == 1
    m.data(m.index(950, COL_INDEX["name"]))
    assert m.page_fetches == 2
    # default order matches repo.query_leads(created_at desc)
    first = [r["id"] for r in repo.query_leads(None, "created_at", "desc", 5, 0)]
    assert m.ids[:5] == first
    # sort by name (server side) asc / desc
    m.sort(COL_INDEX["name"], Qt.SortOrder.AscendingOrder)
    idle(ctx)
    names = [m.lead_at(i)["name"] for i in range(50)]
    assert names == sorted(names, key=str.lower)
    m.sort(COL_INDEX["rating"], Qt.SortOrder.DescendingOrder)
    idle(ctx)
    ratings = [m.lead_at(i)["rating"] for i in range(40)]
    assert ratings == sorted(ratings, reverse=True)
    # filters use the same semantics as repo.count_leads
    for f in ({"city": ["Pune", "Goa"]}, {"score": ["High"], "has_website": False}, {"text": "dent"},
              {"min_rating": 4.5}, {"pipeline": ["Won"]}):
        m.set_filters(f)
        idle(ctx)
        assert m.rowCount() == repo.count_leads(f), f
        for i in range(min(20, m.rowCount())):
            lead = m.lead_at(i)
            if "city" in f:
                assert lead["city"] in f["city"]
            if "min_rating" in f:
                assert lead["rating"] >= 4.5
    # stale results from superseded queries are ignored
    m.set_filters({"city": ["Pune"]})
    m.set_filters({})
    idle(ctx)
    assert m.rowCount() == 1000


def test_leads_page_debounced_search_and_saved_views(qapp, ctx, repo):
    from leadgen.ui.pages.leads import LeadsPage

    populate(repo, 300)
    page = LeadsPage(ctx)
    idle(ctx)
    assert page.model.rowCount() == 300
    page.search.setText("Dentist")
    pump(100)
    assert page.model.rowCount() == 300  # still debouncing (250 ms)
    wait_for(lambda: page.model.filters.get("text") == "Dentist")
    idle(ctx)
    assert page.model.rowCount() == repo.count_leads({"text": "Dentist"})
    page.filters.score.set_value(["High"])
    idle(ctx)
    vid = page.save_view("Hot dentists")
    views = repo.list_saved_views()
    assert views[0]["id"] == vid and views[0]["filters"] == {"score": ["High"], "text": "Dentist"}
    page.clear_filters()
    idle(ctx)
    assert page.model.rowCount() == 300
    page.apply_view(views[0]["filters"])
    idle(ctx)
    assert page.model.rowCount() == repo.count_leads({"score": ["High"], "text": "Dentist"})
    # column visibility persists
    page.view.setColumnHidden(2, True)
    page.save_state()
    page2 = LeadsPage(ctx)
    assert page2.view.isColumnHidden(2)
    idle(ctx)


# ---------------------------------------------------------------------------
# wizard gating / fresh start
# ---------------------------------------------------------------------------
def test_fresh_install_shows_wizard_then_main_window(qapp, repo):
    from leadgen.ui.pages.wizard import first_run_needed

    assert repo.count_leads() == 0
    assert first_run_needed(repo)
    ctx, state = build(repo, show=False)
    wiz = state["wizard"]
    assert wiz is not None and state["window"] is None
    wiz._show(1)
    assert not wiz.next_btn.isEnabled()  # name required
    wiz.name.setText("Asha Rao")
    assert wiz.next_btn.isEnabled()
    wiz._show(2)
    wiz.cc.setText("44")
    wiz._pick_theme("light")
    wiz._show(6)
    wiz.next()
    pump(50)
    assert state["window"] is not None
    assert repo.get_setting("first_run_done") == "1"
    assert repo.get_setting("user_name") == "Asha Rao"
    assert repo.get_setting("default_country_code") == "44"
    assert repo.get_setting("theme") == "light"
    assert not first_run_needed(repo)
    state["window"].close()
    ctx2, state2 = build(repo, show=False)
    assert state2["wizard"] is None and state2["window"] is not None
    state2["window"].close()
    ctx.wait_all()
    ctx2.wait_all()
    theme.manager().set_mode("dark")


def test_wizard_chrome_check_is_guarded(qapp, monkeypatch):
    import builtins

    from leadgen.ui.pages import wizard

    real = builtins.__import__

    def fake(name, *a, **k):
        if name.endswith("services.scraper") or name == "scraper":
            raise ImportError("not built yet")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    ok, msg = wizard.check_chrome()
    assert ok is False and "isn't installed" in msg


# ---------------------------------------------------------------------------
# bulk actions
# ---------------------------------------------------------------------------
def test_bulk_actions(qapp, ctx, repo):
    from leadgen.ui.pages.leads import LeadsPage
    from leadgen.ui.widgets import ToastManager
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    ctx.toasts = ToastManager(host)
    populate(repo, 50)
    page = LeadsPage(ctx)
    idle(ctx)
    ids = page.model.ids[:5]
    page.model.set_checked(ids)
    assert page.bulk.isVisibleTo(page) and "5 selected" in page.bulk.count.text()

    page.bulk_set("pipeline", "Won")
    idle(ctx)
    assert all(repo.get_lead(i)["pipeline"] == "Won" for i in ids)
    page.bulk_set("score", "Low")
    idle(ctx)
    assert all(repo.get_lead(i)["score"] == "Low" for i in ids)
    page.bulk_tag("vip", add=True)
    idle(ctx)
    assert all("vip" in repo.get_lead(i)["tags"].split(",") for i in ids)
    page.bulk_tag("vip", add=False)
    idle(ctx)
    assert all("vip" not in repo.get_lead(i)["tags"].split(",") for i in ids)

    got = []
    page.queueRequested.connect(got.append)
    page.model.set_checked(ids)
    page.request_queue()
    assert got == [page.model.checked_ids()]
    assert not any("later update" in m for _, m in ctx.toasts.history)   # Outreach exists now (F2)

    page.suppress_ids(ids[:2], confirm=False)
    idle(ctx)
    for i in ids[:2]:
        lead = repo.get_lead(i)
        assert lead["status"] == "optout" and repo.is_suppressed(lead["phone_norm"])

    page.delete_ids(ids[2:4], confirm=False)
    idle(ctx)
    assert all(repo.get_lead(i) is None for i in ids[2:4])
    assert page.model.rowCount() == 48

    out = repo.db.path.replace("leadgen.db", "sel.csv")
    page.export_to(out, None, ids[:1] + ids[4:5])
    idle(ctx)
    with open(out, encoding="utf-8-sig") as fh:
        assert len(fh.read().strip().splitlines()) == 3


def test_lead_detail_edits_write_through(qapp, ctx, repo):
    from leadgen.ui.pages.leads import LeadsPage

    populate(repo, 5)
    page = LeadsPage(ctx)
    idle(ctx)
    lid = page.model.ids[0]
    page.model.lead_at(0)
    d = page.open_detail(lid)
    d.pipeline.setCurrentText("Replied")
    d.tags.add("callback")
    d.notes.setPlainText("Asked for a quote")
    d._save_notes()
    lead = repo.get_lead(lid)
    assert lead["pipeline"] == "Replied" and "callback" in lead["tags"] and lead["notes"] == "Asked for a quote"
    assert page.model.lead_at(0)["pipeline"] == "Replied"  # model patched in place
    assert any(a["kind"] == "update" for a in repo.get_activity(lid))


# ---------------------------------------------------------------------------
# workers / search
# ---------------------------------------------------------------------------
class FakeScraper:
    def __init__(self, repo, *, on_log=None, on_progress=None, on_lead=None, **kw):
        self.repo, self.on_log, self.on_progress, self.on_lead, self.kw = repo, on_log, on_progress, on_lead, kw
        self.paused = False
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def run(self, niches, cities, **opts):
        self.on_log(f"Query 1/1: {niches[0]} in {cities[0]}")
        lid, new = self.repo.upsert_lead({"name": "Fake Dental", "phone": "9876543210", "city": cities[0],
                                          "niche": niches[0]})
        self.on_progress(1, 1, f"Query 1/1: {niches[0]} in {cities[0]} - place 1/1")
        self.on_lead(lid, "Fake Dental", new)
        return {"queries": 1, "found": 1, "new": 1, "duplicates": 0, "skipped": 0, "cancelled": False,
                "error": None}


def test_search_page_runs_scraper_worker(qapp, ctx, repo):
    from leadgen.ui.pages.search import SearchPage, estimate

    assert estimate(2, 3, 10)[0] == 6
    repo.create_project("Dental")
    page = SearchPage(ctx)
    assert not page.run_btn.isEnabled()
    page.niches.add("Dentist")
    page.cities.add("Pune")
    changed = []
    ctx.leadsChanged.connect(lambda: changed.append(1))
    assert page.start(scraper_factory=FakeScraper)
    wait_for(lambda: page.worker is None)
    pump(50)
    assert page.state == "done"
    assert page.stats["new"] == 1 and page.feed.count() == 1
    assert repo.count_leads() == 1 and changed


def test_run_button_click_does_not_pass_checked_flag_as_factory(qapp, ctx, repo, monkeypatch):
    """Regression: clicked(False) used to arrive as scraper_factory=False -> "'bool' object is not callable"."""
    from leadgen import workers
    from leadgen.ui.pages.search import SearchPage

    seen = {}

    class CapturingWorker(workers.ScrapeWorker):
        def __init__(self, *a, **kw):
            seen["factory"] = kw.get("scraper_factory", "missing")
            super().__init__(*a, **kw)

        def start(self):  # never launch a real browser from the test
            seen["started"] = True

    monkeypatch.setattr(workers, "ScrapeWorker", CapturingWorker)
    repo.create_project("Dental")
    page = SearchPage(ctx)
    page._engine_ok = True
    page.niches.add("Dentist")
    page.cities.add("Pune")
    page.run_btn.click()
    assert seen.get("started") and seen["factory"] is None


def test_scrape_worker_pause_cancel_plumbing(qapp, repo):
    from leadgen.workers import ScrapeWorker

    made = []

    class Slow(FakeScraper):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            made.append(self)

        def run(self, niches, cities, **opts):
            self.cancelled.wait(5)
            return {"cancelled": self.cancelled.is_set()}

    w = ScrapeWorker(repo, ["a"], ["b"], scraper_factory=Slow)
    results = []
    w.result.connect(results.append)
    w.start()
    wait_for(lambda: made)
    w.pause()
    assert made[0].paused
    w.resume()
    assert not made[0].paused
    w.cancel()
    assert w.wait(3000)
    pump(50)
    assert results == [{"cancelled": True}]


# ---------------------------------------------------------------------------
# no heavy DB work on the UI thread
# ---------------------------------------------------------------------------
def test_heavy_db_work_never_runs_on_ui_thread(qapp, ctx, repo, monkeypatch):
    from leadgen.services import exporter
    from leadgen.ui.pages import dashboard, leads as leads_mod, leads_model, settings as settings_mod
    from leadgen.ui.pages.dashboard import DashboardPage
    from leadgen.ui.pages.leads import LeadsPage
    from leadgen.ui.widgets import ToastManager
    from PySide6.QtWidgets import QWidget

    populate(repo, 400)
    main = threading.main_thread()
    on_ui: list[str] = []
    called: set[str] = set()

    def guard(obj, name):
        orig = getattr(obj, name)

        def wrapper(*a, **k):
            called.add(name)
            if threading.current_thread() is main:
                on_ui.append(name)
            return orig(*a, **k)
        monkeypatch.setattr(obj, name, wrapper)

    for name in ("stats", "iter_leads", "bulk_set", "add_tags", "remove_tags", "backup_db", "delete_lead",
                 "query_leads"):
        guard(repo, name)
    guard(leads_model, "sorted_ids")
    guard(leads_mod, "sorted_ids") if hasattr(leads_mod, "sorted_ids") else None
    guard(dashboard, "dashboard_data")
    guard(exporter, "export_csv")
    guard(settings_mod, "score_preview")
    guard(settings_mod, "rescore_all")

    host = QWidget()
    ctx.toasts = ToastManager(host)
    dash = DashboardPage(ctx)
    dash.refresh()
    idle(ctx)
    assert dash.views.currentWidget() is dash.content
    page = LeadsPage(ctx)
    idle(ctx)
    page.model.set_filters({"city": ["Pune"]})
    idle(ctx)
    page.model.sort(1, Qt.SortOrder.AscendingOrder)
    idle(ctx)
    for r in range(0, page.model.rowCount(), 7):   # scrolling = paged PK fetches only
        page.model.lead_at(r)
    page.model.set_checked(page.model.ids[:3])
    page.bulk_set("pipeline", "Contacted")
    page.bulk_tag("x")
    idle(ctx)
    page.export_to(repo.db.path.replace("leadgen.db", "all.csv"), {}, None)
    page.delete_ids(page.model.ids[:2], confirm=False)
    idle(ctx)
    sc = settings_mod.ScoringSection(ctx)
    sc.preview()
    sc.apply()
    data = settings_mod.DataSection(ctx)
    data.backup()
    idle(ctx)
    assert on_ui == [], f"heavy DB work ran on the UI thread: {on_ui}"
    assert {"dashboard_data", "sorted_ids", "bulk_set", "add_tags", "export_csv", "delete_lead", "score_preview",
            "rescore_all", "backup_db"} <= called
    # the only UI-thread reads are bounded page fetches
    assert leads_model.PAGE_SIZE <= 200
