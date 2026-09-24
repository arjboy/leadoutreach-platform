import threading
from pathlib import Path

from leadgen.services.scraper import (BLOCK_MESSAGE, MapsScraper, build_query_url, parse_feed_links,
                                      parse_place_html)

FIX = Path(__file__).parent / "fixtures"


def fx(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_parse_place_full():
    d = parse_place_html(fx("place_full.html"))
    assert d["name"] == "Sharma Wedding Photography"
    assert d["rating"] == 4.7
    assert d["reviews"] == 1214
    assert d["address"] == "12 MP Nagar, Bhopal, MP 462011"
    assert d["website"] == "https://sharmaphoto.example.in/"
    assert d["phone"] == "089828 40562"
    assert d["schedule"].startswith("Sunday")


def test_parse_place_missing_fields_are_none():
    d = parse_place_html(fx("place_minimal.html"))
    assert d["name"] == "Raj Studio"
    assert d["phone"] is None and d["website"] is None
    assert d["rating"] is None and d["reviews"] is None
    assert d["address"] == "Arera Colony, Bhopal"


def test_parse_place_garbage():
    assert parse_place_html("")["name"] is None


def test_parse_feed_links_unique_and_only_places():
    links = parse_feed_links(fx("feed.html"))
    assert len(links) == 4
    assert all("/maps/place/" in u for u in links)
    assert links[0].startswith("https://www.google.com/maps/place/Sharma")


def test_build_query_url():
    u = build_query_url("wedding photographers", "Bhopal")
    assert u == "https://www.google.com/maps/search/wedding%20photographers%20in%20Bhopal"
    assert "&" not in build_query_url("a&b", "c/d")


def test_place_url_exists(repo):
    assert not repo.place_url_exists("https://x/maps/place/a")
    repo.upsert_lead({"name": "A", "place_url": "https://x/maps/place/a"})
    assert repo.place_url_exists("https://x/maps/place/a")
    assert not repo.place_url_exists("")


# ---------------- engine with fake driver ----------------

def _place(name, phone=None, rating=None, website=None):
    parts = [f"<h1>{name}</h1>"]
    if rating is not None:
        parts.append(f'<div class="F7nice"><span aria-label="{rating} stars "></span>'
                     f'<span aria-label="10 reviews"></span></div>')
    inner = ""
    if phone:
        inner += f'<button aria-label="Phone: {phone}">{phone}</button>'
    if website:
        inner += f'<a data-item-id="authority" href="{website}">w</a>'
    parts.append(f'<div aria-label="Information for {name}">{inner}</div>')
    return "<html><body>" + "".join(parts) + "</body></html>"


class FakeDriver:
    def __init__(self, pages, feed_links, on_get=None):
        self.pages = pages
        self.feed_links = feed_links
        self.current_url = ""
        self.page_source = ""
        self.visited = []
        self.quit_called = False
        self.on_get = on_get

    def get(self, url):
        self.current_url = url
        self.visited.append(url)
        if self.on_get:
            self.on_get(url)
        if "/maps/search/" in url:
            anchors = "".join(f'<a href="{u}">x</a>' for u in self.feed_links)
            self.page_source = f'<html><body><div role="feed">{anchors}</div></body></html>'
        else:
            base = url.replace("?hl=en", "").replace("&hl=en", "")
            self.page_source = self.pages.get(base, "<html><body>nothing</body></html>")

    def execute_script(self, *a, **k):
        return None

    def quit(self):
        self.quit_called = True


def mk(repo, driver, **kw):
    kw.setdefault("delay", (0, 0))
    return MapsScraper(repo, driver_factory=lambda: driver, scroll_pause=0, page_timeout=0.3, **kw)


U = [f"https://www.google.com/maps/place/P{i}/data=!{i}" for i in range(4)]


def pages4():
    return {
        U[0]: _place("Alpha", phone="089828 40562", rating=4.8, website="https://a.in"),
        U[1]: _place("Beta", phone="98765 43210", rating=3.2),
        U[2]: _place("Gamma", rating=4.1),  # no phone
        U[3]: _place("Delta", phone="91111 22222", rating=2.0),
    }


def test_run_saves_leads_immediately_and_fires_callbacks(repo):
    saved_at_get = []
    d = FakeDriver(pages4(), U)
    d.on_get = lambda url: saved_at_get.append(repo.count_leads())
    logs, prog, leads = [], [], []
    s = mk(repo, d, on_log=logs.append, on_progress=lambda a, b, c: prog.append((a, b, c)),
           on_lead=lambda i, n, new: leads.append((i, n, new)))
    r = s.run(["photographers"], ["Bhopal"])
    assert r["queries"] == 1 and r["found"] == 4 and r["new"] == 4
    assert r["cancelled"] is False and r["error"] is None
    assert saved_at_get[-1] == 3  # 4th place fetched only after previous 3 were already stored
    assert [n for _, n, _ in leads] == ["Alpha", "Beta", "Gamma", "Delta"]
    assert all(new for *_, new in leads) and prog and logs
    assert d.quit_called
    row = repo.get_lead(leads[0][0])
    assert row["source"] == "maps" and row["niche"] == "photographers" and row["city"] == "Bhopal"
    assert row["phone_norm"] == "918982840562" and row["place_url"] == U[0]
    assert row["score"] == "Low" and row["rating"] == 4.8
    assert repo.get_lead(leads[1][0])["score"] == "High"
    s2 = repo.list_searches()[0]
    assert s2["status"] == "done" and s2["new_count"] == 4


def test_dedupes_existing_place_urls(repo):
    repo.upsert_lead({"name": "Alpha", "place_url": U[0]})
    d = FakeDriver(pages4(), U)
    r = mk(repo, d).run(["x"], ["y"])
    assert r["duplicates"] == 1 and r["new"] == 3
    assert not any(v.startswith(U[0]) for v in d.visited)


def test_max_per_query(repo):
    r = mk(repo, FakeDriver(pages4(), U)).run(["x"], ["y"], max_per_query=2)
    assert r["new"] == 2


def test_filters(repo):
    r = mk(repo, FakeDriver(pages4(), U)).run(["x"], ["y"], min_rating=3.0, skip_no_phone=True)
    # Delta rating 2.0 filtered, Gamma no phone filtered
    assert r["new"] == 2 and r["skipped"] == 2
    names = {x["name"] for x in repo.query_leads()}
    assert names == {"Alpha", "Beta"}


def test_min_rating_keeps_unrated(repo):
    pages = {U[0]: _place("NoRating", phone="98765 43210")}
    r = mk(repo, FakeDriver(pages, U[:1])).run(["x"], ["y"], min_rating=4.0)
    assert r["new"] == 1


def test_cancel_mid_run(repo):
    holder = {}
    d = FakeDriver(pages4(), U)
    s = mk(repo, d, on_lead=lambda i, n, new: holder["s"].cancel() if n == "Beta" else None)
    holder["s"] = s
    r = s.run(["x"], ["y"])
    assert r["cancelled"] is True and r["new"] == 2
    assert d.quit_called
    assert repo.list_searches()[0]["status"] == "cancelled"


def test_block_page_stops_cleanly(repo):
    pages = pages4()
    pages[U[1]] = "<html><body>Our systems have detected unusual traffic from your network</body></html>"
    d = FakeDriver(pages, U)
    r = mk(repo, d).run(["x"], ["y", "z"])
    assert r["error"] == BLOCK_MESSAGE and r["new"] == 1 and r["queries"] == 1
    assert d.quit_called
    assert repo.list_searches()[0]["status"] == "blocked"


def test_consent_redirect_detected(repo):
    class D(FakeDriver):
        def get(self, url):
            super().get(url)
            self.current_url = "https://consent.google.com/m?continue=" + url
            self.page_source = "<html></html>"

    r = mk(repo, D({}, [])).run(["x"], ["y"])
    assert r["error"] and r["new"] == 0


def test_bad_page_retried_once_then_skipped(repo):
    pages = pages4()
    del pages[U[1]]
    d = FakeDriver(pages, U)
    r = mk(repo, d).run(["x"], ["y"])
    assert r["new"] == 3 and r["skipped"] == 1
    assert sum(1 for v in d.visited if v.startswith(U[1])) == 2


def test_driver_start_failure_reports_error(repo):
    def boom():
        raise RuntimeError("no chrome")
    s = MapsScraper(repo, driver_factory=boom)
    r = s.run(["x"], ["y"])
    assert r["error"] and r["new"] == 0


def test_pause_resume(repo):
    d = FakeDriver(pages4(), U)
    s = mk(repo, d)
    s.pause()
    out = {}
    t = threading.Thread(target=lambda: out.update(r=s.run(["x"], ["y"])))
    t.start()
    t.join(0.5)
    assert t.is_alive() and repo.count_leads() == 0
    s.resume()
    t.join(10)
    assert out["r"]["new"] == 4


def test_check_chrome_returns_tuple():
    ok, msg = MapsScraper.check_chrome()
    assert isinstance(ok, bool) and isinstance(msg, str) and msg


def test_parse_strips_icon_font_glyphs():
    html = ('<h1>X</h1><div aria-label="Information for X">'
            '<button data-item-id="address">\ue0c8Main Rd, Bhopal</button>'
            '<button aria-label="Phone: 1">\ue0b0098934 04088</button></div>')
    d = parse_place_html(html)
    assert d["address"] == "Main Rd, Bhopal" and d["phone"] == "098934 04088"
