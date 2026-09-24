import threading
from pathlib import Path

from leadgen.services import enrichment as en

FIX = Path(__file__).parent / "fixtures"


def fx(n):
    return (FIX / n).read_text(encoding="utf-8")


class Resp:
    def __init__(self, text="", status=200, ctype="text/html"):
        self.text, self.status_code, self.headers = text, status, {"content-type": ctype}


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, timeout=None, headers=None):
        self.calls.append(url)
        return self.routes.get(url, Resp("", 404))


def test_email_syntax():
    assert en.is_valid_email_syntax("A@b.co")
    for bad in ("", "a@b", "a@@b.com", "a b@c.com", "a..b@c.com", "@c.com", "a@-c.com"):
        assert not en.is_valid_email_syntax(bad), bad


def test_extract_filters_and_dedupes():
    emails = en.extract_emails_from_html(fx("site_contact.html"))
    assert emails == ["info@sharmaphoto.example.in", "sales@vendor.com"]


def test_extract_instagram():
    assert en.extract_instagram(fx("site_contact.html")) == "https://www.instagram.com/sharma_photo/"
    assert en.extract_instagram(fx("site_home.html")) is None
    assert en.extract_instagram("") is None


def test_find_emails_prefers_same_domain():
    s = FakeSession({
        "https://sharmaphoto.in/robots.txt": Resp("", 404),
        "https://sharmaphoto.in": Resp(fx("site_home.html")),
        "https://sharmaphoto.in/contact": Resp(fx("site_contact.html")),
    })
    assert en.find_emails("sharmaphoto.in", session=s) == [
        "hello@sharmaphoto.in", "info@sharmaphoto.example.in", "sales@vendor.com"]
    s2 = FakeSession({"https://x.com": Resp("mail z@other.com and a@x.com")})
    assert en.find_emails("https://x.com", session=s2) == ["a@x.com", "z@other.com"]


def test_robots_disallow_skips_fetch():
    s = FakeSession({
        "https://blocked.com/robots.txt": Resp("User-agent: *\nDisallow: /\n"),
        "https://blocked.com": Resp("a@blocked.com"),
    })
    assert en.find_emails("https://blocked.com", session=s) == []
    assert "https://blocked.com" not in s.calls


def test_network_errors_are_swallowed():
    class Boom:
        def get(self, *a, **k):
            raise OSError("down")
    assert en.find_emails("https://x.com", session=Boom()) == []


def test_enrich_leads(repo):
    a, _ = repo.upsert_lead({"name": "A", "website": "https://sharmaphoto.in", "phone": "98765 43210"})
    b, _ = repo.upsert_lead({"name": "B", "website": "https://sharmaphoto.in", "email": "keep@me.com"})
    c, _ = repo.upsert_lead({"name": "C", "phone": "98765 43211"})
    s = FakeSession({"https://sharmaphoto.in/contact": Resp(fx("site_contact.html")),
                     "https://sharmaphoto.in": Resp(fx("site_home.html"))})
    prog = []
    r = en.enrich_leads(repo, [a, b, c], on_progress=lambda *x: prog.append(x), session=s, delay=(0, 0))
    assert r["emails_found"] == 1 and r["instagram_found"] == 1 and r["skipped"] == 2
    assert repo.get_lead(a)["email"] == "hello@sharmaphoto.in"
    assert repo.get_lead(a)["instagram"] == "https://www.instagram.com/sharma_photo/"
    assert repo.get_lead(b)["email"] == "keep@me.com"
    assert len(prog) == 3


def test_enrich_cancel(repo):
    a, _ = repo.upsert_lead({"name": "A", "website": "https://sharmaphoto.in"})
    ev = threading.Event()
    ev.set()
    r = en.enrich_leads(repo, [a], cancel_event=ev, session=FakeSession({}), delay=(0, 0))
    assert r["cancelled"] is True and r["processed"] == 0
