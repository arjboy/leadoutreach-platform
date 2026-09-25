"""Regression tests for the security audit (docs/SECURITY_REPORT.md). Each test pins one finding."""
from __future__ import annotations

import http.server
import socket
import threading
import zipfile

import pytest

from leadgen.services import exporter, importer, netguard


# ----------------------------------------------------------------------------- SSRF (SEC-02)
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://LOCALHOST./", "http://[::1]/", "http://0.0.0.0/",
    "http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/", "http://192.168.1.1/", "http://172.16.0.1/",
    "http://2130706433/", "http://0x7f000001/", "http://0177.0.0.1/", "http://127.1/", "http://[::ffff:127.0.0.1]/",
    "http://[fd00::1]/", "http://[fe80::1]/", "http://100.64.0.1/", "http://printer.local/", "http://foo.internal/",
    "file:///C:/Windows/win.ini", "ftp://example.com/", "gopher://example.com/", "javascript:alert(1)",
    "http://user:pw@example.com/", "http:///nohost", "",
])
def test_check_url_refuses_unsafe(url):
    with pytest.raises(netguard.UnsafeURL):
        netguard.check_url(url)


@pytest.mark.parametrize("url", ["https://example.com/contact", "http://93.184.216.34/", "https://[2606:4700::1111]/"])
def test_check_url_allows_public(url):
    netguard.check_url(url)


class _H(http.server.BaseHTTPRequestHandler):
    hits = 0

    def do_GET(self):  # noqa: N802
        type(self).hits += 1
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html>secret internal page a@internal.test</html>")

    def log_message(self, *a):
        pass


@pytest.fixture()
def local_server():
    _H.hits = 0
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def test_real_session_cannot_reach_loopback_even_with_a_dns_name(local_server, monkeypatch):
    """DNS rebinding / a hostname that resolves to 127.0.0.1: refused at connect time, the server never sees a request."""
    real = socket.getaddrinfo

    def fake(host, port, *a, **k):
        if host == "rebind.example":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        return real(host, port, *a, **k)

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    s = netguard.make_session()
    with pytest.raises(Exception) as ei:
        netguard.safe_get(s, f"http://rebind.example:{local_server}/", timeout=3)
    assert "blocked" in str(ei.value).lower() or isinstance(ei.value, netguard.UnsafeURL)
    assert _H.hits == 0


def test_real_session_refuses_direct_loopback_ip(local_server):
    s = netguard.make_session()
    with pytest.raises(netguard.UnsafeURL):
        netguard.safe_get(s, f"http://127.0.0.1:{local_server}/", timeout=3)
    assert _H.hits == 0


def test_mixed_answers_are_refused(monkeypatch):
    def fake(host, port, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", port))]
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    with pytest.raises(netguard.UnsafeURL):
        netguard.resolve_public("mixed.example", 80)


def test_redirect_to_internal_host_is_refused():
    class R:
        def __init__(self, code, loc=None):
            self.status_code, self.headers, self.encoding = code, ({"location": loc} if loc else {}), "utf-8"

        def iter_content(self, n):
            return iter([b"x"])

        def close(self):
            pass

    class S:
        adapters, max_redirects = {}, 3

        def __init__(self):
            self.calls = []

        def get(self, url, **kw):
            self.calls.append(url)
            return R(302, "http://169.254.169.254/latest/meta-data/")

    s = S()
    with pytest.raises(netguard.UnsafeURL):
        netguard.safe_get(s, "https://example.com/", timeout=3)
    assert s.calls == ["https://example.com/"]


def test_response_size_is_capped():
    class R:
        status_code, headers, encoding = 200, {"content-type": "text/html"}, "utf-8"

        def iter_content(self, n):
            for _ in range(1000):
                yield b"a" * 65536

        def close(self):
            pass

    class S:
        adapters, max_redirects = {}, 3

        def get(self, url, **kw):
            return R()

    p = netguard.safe_get(S(), "https://example.com/", max_bytes=200_000)
    assert len(p.text) <= 200_000


def test_enrichment_skips_internal_websites(local_server):
    from leadgen.services import enrichment
    assert enrichment.find_emails(f"http://127.0.0.1:{local_server}/") == []
    assert enrichment.find_emails(f"localhost:{local_server}") == []
    assert _H.hits == 0


# ----------------------------------------------------------------------------- formula injection (SEC-01)
@pytest.mark.parametrize("v", ["=1+1", "=HYPERLINK(\"http://x\",\"a\")", "+cmd|' /C calc'!A0", "-2+3", "@SUM(A1)",
                               "\t=1", "\r=1", "  =1+1", "=cmd|' /C calc'!A0"])
def test_safe_cell_neutralises_formulas(v):
    assert exporter.safe_cell(v).startswith("'")


@pytest.mark.parametrize("v", ["Acme Dental", "+91 98200 07919", "-12.5", "(022) 2345 6789", "", None, 4.5, 12])
def test_safe_cell_leaves_normal_values(v):
    assert exporter.safe_cell(v) == v


def _lead_rows():
    row = {c: "" for c in exporter.EXPORT_COLUMNS}
    row.update(name="=HYPERLINK(\"http://evil\",\"click\")", notes="@SUM(1+1)", tags="-1+2", phone="+91 98200 07919",
               project_name="=evil()", rating=4.5)
    return [row]


def test_csv_export_neutralises_formulas(tmp_path):
    import csv
    p = tmp_path / "o.csv"
    exporter.export_csv(p, rows=_lead_rows())
    with open(p, newline="", encoding="utf-8-sig") as fh:
        r = list(csv.DictReader(fh))[0]
    assert r["name"].startswith("'=") and r["notes"].startswith("'@") and r["tags"].startswith("'-")
    assert r["project"].startswith("'=")
    assert r["phone"] == "+91 98200 07919"


def test_xlsx_export_never_writes_formula_cells(tmp_path):
    from openpyxl import load_workbook
    p = tmp_path / "o.xlsx"
    exporter.export_xlsx(p, rows=_lead_rows())
    wb = load_workbook(p)
    for row in wb.active.iter_rows():
        for c in row:
            assert c.data_type != "f", f"formula cell {c.coordinate}: {c.value!r}"


# ----------------------------------------------------------------------------- import limits (SEC-05)
def test_import_rejects_oversized_csv(tmp_path, monkeypatch):
    p = tmp_path / "big.csv"
    p.write_text("name,phone\nA,9820007919\n", encoding="utf-8")
    monkeypatch.setattr(importer, "MAX_CSV_BYTES", 10)
    with pytest.raises(importer.ImportLimitError):
        list(importer._read_csv(p))


def test_import_rejects_too_many_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(importer, "MAX_ROWS", 3)
    from leadgen.db.repo import Repo
    repo = Repo(tmp_path / "t.db")
    rows = [{"name": f"L{i}", "phone": f"98200{i:05d}"} for i in range(10)]
    with pytest.raises(importer.ImportLimitError):
        importer._import_rows(rows, repo, "91", "csv")
    assert repo.count_leads() == 0            # the transaction rolled back: nothing half-imported


def test_import_caps_cell_length_and_strips_control_chars(tmp_path):
    from leadgen.db.repo import Repo
    repo = Repo(tmp_path / "t.db")
    rows = [{"name": "Acme\x00\x07 Co" + "x" * 50_000, "phone": "9820007919", "notes": "n"}]
    importer._import_rows(rows, repo, "91", "csv")
    lead = repo.query_leads()[0]
    assert "\x00" not in lead["name"] and "\x07" not in lead["name"]
    assert len(lead["name"]) <= importer.MAX_CELL_CHARS


def test_xlsx_zip_bomb_is_refused(tmp_path, monkeypatch):
    p = tmp_path / "bomb.xlsx"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", "0" * 5_000_000)
    monkeypatch.setattr(importer, "MAX_XLSX_UNCOMPRESSED", 1_000_000)
    from leadgen.db.repo import Repo
    repo = Repo(tmp_path / "t.db")
    with pytest.raises(importer.ImportLimitError):
        importer.import_xlsx(p, repo)


def test_not_a_zip_is_refused_cleanly(tmp_path):
    p = tmp_path / "fake.xlsx"
    p.write_bytes(b"not a zip")
    from leadgen.db.repo import Repo
    with pytest.raises(importer.ImportLimitError):
        importer.import_xlsx(p, Repo(tmp_path / "t.db"))


# ----------------------------------------------------------------------------- scraper link steering (SEC-09)
@pytest.mark.parametrize("href,ok", [
    ("/maps/place/Foo/@1,2", True), ("https://www.google.com/maps/place/X", True),
    ("https://www.google.co.in/maps/place/X", True), ("https://evil.example/maps/place/x", False),
    ("//evil.com/maps/place/x", False), ("http://www.google.com/maps/place/x", False),
    ("https://google.com.evil.com/maps/place/x", False), ("javascript:/maps/place/", False),
])
def test_only_google_maps_listing_links_are_followed(href, ok):
    from leadgen.services.scraper import is_maps_place_link, parse_feed_links
    assert is_maps_place_link(href) is ok
    assert (parse_feed_links(f'<a href="{href}">x</a>') == [href]) is ok


# ----------------------------------------------------------------------------- data-subject export (SEC-10)
def test_lead_data_export_includes_messages_and_contact_history(tmp_path):
    import json
    from leadgen.db.repo import Repo
    from leadgen.services import outreach
    repo = Repo(tmp_path / "t.db")
    lid, _ = repo.upsert_lead({"name": "A", "phone": "9893199370", "phone_norm": "919893199370"})
    outreach.enqueue(repo, [lid], "whatsapp", body="Hello {name}")
    p = tmp_path / "lead.json"
    assert exporter.export_lead_data(repo, lid, p)
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["messages_queued_or_sent"] and "Hello A" in d["messages_queued_or_sent"][0]["body"]
    assert "contact_history" in d


def test_guarded_connection_path_actually_fetches_when_the_address_is_allowed(local_server, monkeypatch):
    """Positive control: the pinned-connection machinery works (only the public-address policy is relaxed here)."""
    monkeypatch.setattr(netguard, "is_public_ip", lambda ip: True)
    page = netguard.safe_get(netguard.make_session(), f"http://127.0.0.1:{local_server}/", timeout=5)
    assert page.status_code == 200 and "secret internal page" in page.text and _H.hits == 1
