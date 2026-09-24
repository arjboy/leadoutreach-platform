import csv
import json
import sqlite3

from openpyxl import Workbook, load_workbook

from leadgen.db.repo import Repo
from leadgen.services.exporter import export_csv, export_lead_data, export_xlsx
from leadgen.services.importer import import_csv, import_legacy_db, import_xlsx


def test_csv_import_export_roundtrip(repo, tmp_path):
    src = tmp_path / "in.csv"
    src.write_text(
        "Business,Mobile,E-mail,URL,City,Rating,Reviews,Tags\n"
        'Alpha,089828 40562,a@a.com,a.com,Bhopal,4.6,"1,234","vip,wedding"\n'
        "Beta,98931-99370,,,Indore,,,\n"
        "Alpha again,+91 89828 40562,,,,,,\n"
        ",9999999999,,,,,,\n"
        "Bad Phone,123,,,,,,\n",
        encoding="utf-8")
    counts = import_csv(src, repo, "91")
    assert counts == {"added": 2, "duplicate": 1, "invalid": 2}
    a = repo.query_leads({"text": "Alpha"})[0]
    assert a["phone_norm"] == "918982840562" and a["reviews"] == 1234 and a["rating"] == 4.6
    assert a["tags"] == "vip,wedding" and a["consent"] == "csv_import" and a["score"] == "Low"
    assert repo.query_leads({"text": "Beta"})[0]["rating"] is None

    out = tmp_path / "out.csv"
    assert export_csv(out, repo=repo) == 2
    with open(out, encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert {r["name"] for r in rows} == {"Alpha", "Beta"}

    r2 = Repo(tmp_path / "second.db")
    assert import_csv(out, r2)["added"] == 2
    r2.close()
    assert export_csv(tmp_path / "f.csv", repo=repo, filters={"city": "Indore"}) == 1
    assert export_csv(tmp_path / "g.csv", rows=repo.query_leads({"city": "Bhopal"})) == 1


def test_xlsx_import_export(repo, tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Title", "Phone", "Website", "Rating"])
    ws.append(["Xl One", "9893199370", "", 3.2])
    ws.append(["Xl Two", "9893199371", "x.com", 4.9])
    ws.append([None, None, None, None])
    p = tmp_path / "in.xlsx"
    wb.save(p)
    assert import_xlsx(p, repo) == {"added": 2, "duplicate": 0, "invalid": 0}
    assert import_xlsx(p, repo)["duplicate"] == 2
    out = tmp_path / "out.xlsx"
    assert export_xlsx(out, repo=repo) == 2
    ws2 = load_workbook(out).active
    assert ws2.max_row == 3 and ws2["A1"].value == "name"


def test_export_lead_data(repo, tmp_path):
    lid, _ = repo.upsert_lead({"name": "A", "phone": "9893199370"})
    repo.log_activity(lid, "note", "hi")
    p = tmp_path / "lead.json"
    assert export_lead_data(repo, lid, p)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["lead"]["name"] == "A" and data["activity"][0]["detail"] == "hi"
    assert not export_lead_data(repo, 9999, tmp_path / "none.json")


def make_legacy(path):
    c = sqlite3.connect(path)
    c.executescript("""
      CREATE TABLE leads (phone TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT, source TEXT, rating REAL,
        website TEXT, instagram TEXT, status TEXT NOT NULL DEFAULT 'new', variant INTEGER DEFAULT 0,
        first_seen TEXT NOT NULL DEFAULT (datetime('now')), last_sent TEXT);
      CREATE TABLE optouts (phone TEXT PRIMARY KEY, reason TEXT, optout_at TEXT NOT NULL DEFAULT (datetime('now')));
    """)
    c.executemany(
        "INSERT INTO leads(phone, name, city, source, rating, website, status, first_seen, last_sent) "
        "VALUES (?,?,?,?,?,?,?,?,?)", [
            ("+919589127474", "Legacy One", "Bhopal", "maps", None, "", "new", "2026-09-12 10:39:59", None),
            ("+919893199370", "Legacy Two", "Indore", "maps", 4.8, "https://x.com", "sent",
             "2026-09-10 08:00:00", "2026-09-11 09:00:00"),
            ("+919000000009", "Legacy Optout", "Delhi", "maps", 3.0, None, "optout", "2026-09-10 08:00:00", None),
            ("bad", "Legacy Bad", "Delhi", "maps", 3.0, None, "new", "2026-09-10 08:00:00", None),
        ])
    c.execute("INSERT INTO optouts(phone, reason) VALUES ('+919000000009', 'stop')")
    c.commit()
    c.close()


def test_legacy_import_and_idempotency(repo, tmp_path):
    legacy = tmp_path / "legacy.db"
    make_legacy(legacy)
    before = (legacy.stat().st_size, legacy.stat().st_mtime_ns)
    counts = import_legacy_db(legacy, repo)
    assert counts == {"added": 3, "duplicate": 0, "invalid": 1, "optouts": 1}
    one = repo.query_leads({"text": "Legacy One"})[0]
    assert one["phone_norm"] == "919589127474" and one["phone"] == "+919589127474"
    assert one["rating"] is None and one["score"] == "High" and one["consent"] == "legacy_import"
    assert one["created_at"] == "2026-09-12 10:39:59"
    two = repo.query_leads({"text": "Legacy Two"})[0]
    assert two["status"] == "sent" and two["last_contacted"] == "2026-09-11 09:00:00" and two["score"] == "Low"
    assert repo.is_suppressed(phone_norm="919000000009")

    again = import_legacy_db(legacy, repo)
    assert again == {"added": 0, "duplicate": 3, "invalid": 1, "optouts": 0}
    assert repo.count_leads() == 3 and len(repo.list_suppression()) == 1
    assert (legacy.stat().st_size, legacy.stat().st_mtime_ns) == before


def test_legacy_import_never_writes(repo, tmp_path):
    legacy = tmp_path / "legacy.db"
    make_legacy(legacy)
    import_legacy_db(legacy, repo)
    c = sqlite3.connect(legacy)
    assert c.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 4
    c.close()
    assert not (tmp_path / "legacy.db-wal").exists()


def test_legacy_tolerates_missing_tables_and_extra_cols(repo, tmp_path):
    p = tmp_path / "min.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE leads (phone TEXT, name TEXT, score TEXT, tags TEXT, pipeline TEXT, email TEXT)")
    c.execute("INSERT INTO leads VALUES ('+919893199370','M','High','a,b','Replied','m@m.com')")
    c.commit()
    c.close()
    assert import_legacy_db(p, repo)["added"] == 1
    row = repo.query_leads()[0]
    assert row["pipeline"] == "Replied" and row["tags"] == "a,b" and row["email"] == "m@m.com"
