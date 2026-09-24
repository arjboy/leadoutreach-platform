import csv
import sqlite3

import pytest

from leadgen.db import migrations
from leadgen.db.connection import Database
from leadgen.db.repo import Repo
from leadgen.services import exporter, importer, outreach
from leadgen.services.scraper import MapsScraper

from .test_scraper_parsing import FakeDriver, U, mk, pages4


def _v1_db(path, with_data=True):
    """A database exactly as shipped before projects (schema v1) with a few rows."""
    db = Database(path)
    c = db.conn()
    c.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    c.executescript(f"BEGIN;\n{migrations._V1}\nINSERT INTO schema_version VALUES (1, datetime('now'));\nCOMMIT;")
    if with_data:
        c.execute("INSERT INTO leads(name, phone_norm, place_url, created_at, updated_at) "
                  "VALUES ('A','911111111111','http://a','2026-01-01 00:00:00','2026-01-01 00:00:00')")
        c.execute("INSERT INTO leads(name, phone_norm, created_at, updated_at) "
                  "VALUES ('B','912222222222','2026-01-01 00:00:00','2026-01-01 00:00:00')")
        c.execute("INSERT INTO searches(niche, city, started_at) VALUES ('n','c','t')")
        c.execute("INSERT INTO campaigns(name, channel, created_at) VALUES ('camp','email','t')")
    return db


# ---------------- migration v2 ----------------

def test_migration_v2_preserves_rows_creates_general(tmp_path):
    db = _v1_db(tmp_path / "v1.db")
    assert migrations.current_version(db) == 1
    assert migrations.migrate(db) == 3
    c = db.conn()
    projs = c.execute("SELECT * FROM projects").fetchall()
    assert [p["name"] for p in projs] == ["General"] and projs[0]["status"] == "active"
    gid = projs[0]["id"]
    assert c.execute("SELECT COUNT(*) FROM leads WHERE project_id = ?", (gid,)).fetchone()[0] == 2
    assert c.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 2
    assert c.execute("SELECT project_id FROM searches").fetchone()[0] == gid
    assert c.execute("SELECT project_id FROM campaigns").fetchone()[0] == gid
    assert c.execute("SELECT phone_norm, place_url FROM leads ORDER BY id").fetchall()[0][1] == "http://a"
    # idempotent
    assert migrations.migrate(db) == 3
    assert c.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 3
    idx = {r["name"] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "ux_leads_phone_norm" not in idx and "ux_leads_place_url" not in idx
    assert {"ux_leads_proj_phone_norm", "ux_leads_proj_place_url", "ix_leads_project"} <= idx
    db.close()


def test_migration_v2_empty_db_creates_no_project(tmp_path):
    db = _v1_db(tmp_path / "e.db", with_data=False)
    migrations.migrate(db)
    assert db.conn().execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
    r = Repo(db)
    assert r.list_projects(include_archived=True) == []
    assert r.get_active_project_id() is None
    r.close()


def test_migration_v2_per_project_uniqueness(tmp_path):
    db = _v1_db(tmp_path / "v1.db")
    r = Repo(db)  # migrates
    gid = r.list_projects()[0]["id"]
    other = r.create_project("Other")
    c = db.conn()
    ins = "INSERT INTO leads(name, phone_norm, place_url, project_id, created_at, updated_at) VALUES ('Z',?,?,?,'t','t')"
    c.execute(ins, ("911111111111", "http://a", other))  # same phone/place in another project: allowed
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(ins, ("911111111111", None, gid))  # same phone twice in one project
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(ins, ("", "http://a", other))
    # NULL project ids cannot slip through: they collide with each other
    c.execute(ins, ("913333333333", None, None))
    with pytest.raises(sqlite3.IntegrityError):
        c.execute(ins, ("913333333333", None, None))
    r.close()


def test_failed_migration_rolls_back(tmp_path, monkeypatch):
    db = _v1_db(tmp_path / "v1.db")
    monkeypatch.setattr(migrations, "MIGRATIONS", [(1, migrations._V1),
                                                   (2, "CREATE TABLE projects (id INTEGER); SELEC bogus;")])
    with pytest.raises(sqlite3.Error):
        migrations.migrate(db)
    assert not db.conn().in_transaction
    assert migrations.current_version(db) == 1
    assert db.conn().execute("SELECT name FROM sqlite_master WHERE name='projects'").fetchone() is None


# ---------------- project CRUD ----------------

def test_create_project_and_defaults(repo):
    assert repo.list_projects() == []
    a = repo.create_project("Restaurants", client="Acme", description="d")
    b = repo.create_project("Salons")
    pa, pb = repo.get_project(a), repo.get_project(b)
    assert pa["name"] == "Restaurants" and pa["client"] == "Acme" and pa["status"] == "active"
    assert pa["color"] != pb["color"] and pa["color"].startswith("#") and len(pa["color"]) == 7
    assert pa["lead_count"] == 0 and pa["new_7d"] == 0 and pa["high_count"] == 0 and pa["last_activity"]
    assert repo.create_project("Custom", color="#abcdef") and repo.list_projects()[-1]["color"] == "#ABCDEF"


def test_duplicate_and_invalid_names_colors(repo):
    repo.create_project("Restaurants")
    with pytest.raises(ValueError, match="already exists"):
        repo.create_project("restaurants ")
    with pytest.raises(ValueError):
        repo.create_project("   ")
    with pytest.raises(ValueError):
        repo.create_project("X", color="red")
    with pytest.raises(ValueError):
        repo.create_project("X", color="#12345'); DROP TABLE leads;--")
    other = repo.create_project("Other")
    with pytest.raises(ValueError, match="already exists"):
        repo.update_project(other, name="RESTAURANTS")
    repo.update_project(other, name="Other")  # renaming to itself is fine
    assert repo.count_leads() == 0


def test_update_archive_unarchive(repo):
    a = repo.create_project("A")
    repo.update_project(a, client="C", description="D", color="#000000", name="AA")
    p = repo.get_project(a)
    assert (p["name"], p["client"], p["description"], p["color"]) == ("AA", "C", "D", "#000000")
    with pytest.raises(ValueError):
        repo.update_project(a, id=99)
    with pytest.raises(ValueError):
        repo.update_project(a, status="deleted")
    with pytest.raises(ValueError):
        repo.update_project(999, name="x")
    repo.set_active_project_id(a)
    repo.archive_project(a)
    assert repo.list_projects() == [] and len(repo.list_projects(include_archived=True)) == 1
    assert repo.get_active_project_id() is None  # archiving the active project drops back to "All projects"
    repo.unarchive_project(a)
    assert [p["id"] for p in repo.list_projects()] == [a]


def test_active_project_setting(repo):
    a = repo.create_project("A")
    assert repo.get_active_project_id() is None
    repo.set_active_project_id(a)
    assert repo.get_active_project_id() == a and repo.get_setting("active_project_id") == str(a)
    with pytest.raises(ValueError):
        repo.set_active_project_id(999)
    repo.set_active_project_id(None)
    assert repo.get_active_project_id() is None
    repo.set_setting("active_project_id", "not-a-number")
    assert repo.get_active_project_id() is None
    repo.set_setting("active_project_id", "999")  # dangling id is ignored
    assert repo.get_active_project_id() is None


def test_ensure_default_project(repo):
    pid = repo.ensure_default_project()
    assert repo.get_project(pid)["name"] == "My first project"
    assert repo.ensure_default_project() == pid and len(repo.list_projects()) == 1


def test_upsert_uses_active_then_default(repo):
    lid, _ = repo.upsert_lead({"name": "Old style", "phone": "9893199370"})  # no project anywhere: default
    default = repo.get_lead(lid)["project_id"]
    assert repo.get_project(default)["name"] == "My first project"
    a = repo.create_project("A")
    repo.set_active_project_id(a)
    l2, _ = repo.upsert_lead({"name": "In A", "phone": "9893199371"})
    assert repo.get_lead(l2)["project_id"] == a
    l3, _ = repo.upsert_lead({"name": "Explicit", "phone": "9893199372"}, project_id=default)
    assert repo.get_lead(l3)["project_id"] == default


# ---------------- per-project dedupe ----------------

def test_same_business_in_two_projects_but_not_twice_in_one(repo):
    a, b = repo.create_project("A"), repo.create_project("B")
    lead = {"name": "Cafe", "phone": "9893199370", "place_url": "http://p/1", "city": "X"}
    l1, new1 = repo.upsert_lead(lead, a)
    l2, new2 = repo.upsert_lead(lead, b)
    l3, new3 = repo.upsert_lead(lead, a)
    assert new1 and new2 and not new3 and l3 == l1 and l1 != l2
    nameonly = {"name": "NoKey", "city": "Y"}
    assert repo.upsert_lead(nameonly, a)[1] and repo.upsert_lead(nameonly, b)[1]
    assert not repo.upsert_lead(nameonly, a)[1]
    assert repo.place_url_exists("http://p/1") and repo.place_url_exists("http://p/1", a)
    c = repo.create_project("C")
    assert not repo.place_url_exists("http://p/1", c)
    assert repo.find_duplicate({"phone_norm": "919893199370"}, c) is None
    assert repo.find_duplicate({"phone_norm": "919893199370"}) is not None


def _seed(repo):
    a, b = repo.create_project("A"), repo.create_project("B")
    repo.upsert_lead({"name": "A1", "phone": "9893199370", "city": "Bhopal", "niche": "cafe", "rating": 3.0}, a)
    repo.upsert_lead({"name": "A2", "phone": "9893199371", "city": "Indore", "niche": "cafe", "rating": 4.9,
                      "website": "x.com"}, a)
    repo.upsert_lead({"name": "B1", "phone": "9893199372", "city": "Delhi", "niche": "salon"}, b)
    return a, b


def test_query_count_filters_and_joined_project_columns(repo):
    a, b = _seed(repo)
    assert repo.count_leads() == 3 and repo.count_leads({"project_id": a}) == 2
    assert repo.count_leads({"project_id": b, "city": "Delhi"}) == 1
    assert repo.count_leads({"project_id": b, "city": "Bhopal"}) == 0
    rows = repo.query_leads({"project_id": a}, sort="name", direction="asc")
    assert [r["name"] for r in rows] == ["A1", "A2"]
    assert {r["project_name"] for r in rows} == {"A"} and rows[0]["project_color"] == repo.get_project(a)["color"]
    allr = repo.query_leads(None, sort="project_name", direction="desc")
    assert [r["project_name"] for r in allr][0] == "B"
    assert len(list(repo.iter_leads({"project_id": a}))) == 2
    assert repo.count_leads({"project_id": a, "text": "A1"}) == 1
    assert repo.count_leads({"project_id": a, "status": ["new"], "score": "High"}) == 1
    # legacy call sites still work; columns that exist on both tables are not ambiguous
    assert repo.query_leads(sort="status")[0]["name"] and repo.query_leads(sort="created_at")


def test_distinct_and_stats_per_project(repo):
    a, b = _seed(repo)
    assert repo.distinct_values("city") == ["Bhopal", "Delhi", "Indore"]
    assert repo.distinct_values("city", project_id=b) == ["Delhi"]
    assert repo.distinct_values("niche", project_id=a) == ["cafe"]
    assert repo.stats()["total"] == 3
    sa = repo.stats(a)
    assert sa["total"] == 2 and sa["new_7d"] == 2 and sa["by_score"] == {"High": 1, "Low": 1}
    assert sa["top_cities"] and {c for c, _ in sa["top_cities"]} == {"Bhopal", "Indore"}
    assert sum(n for _, n in sa["per_day"]) == 2 and sa["by_pipeline"] == {"New": 2}
    ps = repo.project_stats(a)
    assert ps["total"] == 2 and ps["high"] == 1 and ps["searches"] == 0 and ps["last_activity"]
    rows = {p["name"]: p for p in repo.list_projects()}
    assert rows["A"]["lead_count"] == 2 and rows["A"]["new_7d"] == 2 and rows["A"]["high_count"] == 1
    assert rows["B"]["lead_count"] == 1


def test_injection_attempts(repo):
    a, _ = _seed(repo)
    evil = "1 OR 1=1; DROP TABLE leads;--"
    assert repo.count_leads({"project_id": evil}) == 0  # non-numeric project matches nothing
    assert repo.count_leads({"project_id": "abc"}) == 0
    assert repo.count_leads({"project_id": str(a)}) == 2
    assert repo.distinct_values("city", project_id=evil) == []
    assert repo.place_url_exists(evil, evil) is False
    for bad_sort in ("name; DROP TABLE leads", "p.name, (SELECT 1)", "project_name--", "leads.id"):
        assert len(repo.query_leads(None, sort=bad_sort, direction="asc; DROP TABLE leads")) == 3
    with pytest.raises(ValueError):
        repo.distinct_values("project_id")
    with pytest.raises(ValueError):
        repo.distinct_values("city; DROP TABLE leads")
    with pytest.raises(ValueError):
        repo.update_project(a, **{"name = 'x' WHERE 1=1; --": "y"})
    p = repo.create_project("Robert'); DROP TABLE projects;--")
    assert repo.get_project(p)["name"].startswith("Robert")
    assert repo.count_leads() == 3


# ---------------- move / copy / delete ----------------

def test_move_leads_logs_activity_and_merges_duplicates(repo):
    a, b = _seed(repo)
    src = repo.query_leads({"project_id": a}, sort="name", direction="asc")
    repo.upsert_lead({"name": "A1 in B", "phone": "9893199370", "email": "e@x.com"}, b)  # same phone as A1
    out = repo.move_leads([r["id"] for r in src] + [9999], b)
    assert out == {"moved": 1, "merged": 1, "unchanged": 0, "missing": 1}
    assert repo.count_leads({"project_id": a}) == 0 and repo.count_leads({"project_id": b}) == 3
    a2 = repo.query_leads({"project_id": b, "text": "A2"})[0]
    assert any(x["kind"] == "moved" and "A" in x["detail"] and "B" in x["detail"] for x in repo.get_activity(a2["id"]))
    merged = repo.query_leads({"project_id": b, "text": "A1 in B"})[0]
    assert merged["email"] == "e@x.com"
    assert any(x["kind"] == "merged" for x in repo.get_activity(merged["id"]))
    assert repo.get_lead(src[0]["id"]) is None  # source duplicate removed
    assert repo.move_leads([a2["id"]], b)["unchanged"] == 1
    with pytest.raises(ValueError):
        repo.move_leads([a2["id"]], 999)


def test_merge_keeps_history_and_skips_pending_queue(repo):
    a, b = repo.create_project("A"), repo.create_project("B")
    s, _ = repo.upsert_lead({"name": "S", "phone": "9893199370", "tags": "x", "notes": "n1"}, a)
    t, _ = repo.upsert_lead({"name": "T", "phone": "9893199370", "tags": "y"}, b)
    repo.log_activity(s, "note", "history")
    qid = repo.add_queue_item(s, "whatsapp", "hi")
    repo.move_leads([s], b)
    assert repo.get_lead(s) is None
    lead = repo.get_lead(t)
    assert lead["tags"] == "y,x" and "n1" in lead["notes"]
    assert any(x["detail"] == "history" for x in repo.get_activity(t))
    q = repo.get_queue_item(qid)
    assert q["lead_id"] == t and q["status"] == "skipped"


def test_copy_leads(repo):
    a, b = _seed(repo)
    src = repo.query_leads({"project_id": a}, sort="name", direction="asc")
    repo.update_lead(src[0]["id"], {"pipeline": "Won", "status": "sent", "tags": "vip", "notes": "hello",
                                    "last_contacted": "2026-01-01 00:00:00"})
    repo.upsert_lead({"name": "already", "phone": "9893199371"}, b)  # A2's phone exists in B
    out = repo.copy_leads([r["id"] for r in src], b)
    assert out == {"copied": 1, "duplicates": 1}
    assert repo.count_leads({"project_id": a}) == 2  # originals untouched
    c = repo.query_leads({"project_id": b, "text": "A1"})[0]
    assert c["id"] != src[0]["id"] and c["tags"] == "vip" and c["notes"] == "hello" and c["score"] == "High"
    assert c["pipeline"] == "New" and c["status"] == "new" and c["last_contacted"] is None
    assert any(x["kind"] == "copied" for x in repo.get_activity(c["id"]))
    assert repo.copy_leads([c["id"]], b) == {"copied": 0, "duplicates": 1}  # into same project: nothing to do
    assert repo.copy_leads([9999], b) == {"copied": 0, "duplicates": 0}


def test_copy_never_revives_an_opted_out_lead(repo):
    a, b = repo.create_project("A"), repo.create_project("B")
    lid, _ = repo.upsert_lead({"name": "N", "phone": "9893199370"}, a)
    repo.update_lead(lid, {"status": "optout"})
    repo.copy_leads([lid], b)
    assert repo.query_leads({"project_id": b})[0]["status"] == "optout"


def test_suppression_is_global_across_projects(repo):
    a, b = repo.create_project("A"), repo.create_project("B")
    l1, _ = repo.upsert_lead({"name": "N", "phone": "9893199370", "email": "n@x.com"}, a)
    l2, _ = repo.upsert_lead({"name": "N", "phone": "9893199370", "email": "n@x.com"}, b)
    assert outreach.mark_opt_out(repo, l1)
    res = outreach.enqueue(repo, [l2], "whatsapp", body="hi", sender={})
    assert res["suppressed"] == 1 and res["queued"] == 0


def test_delete_project_semantics(repo):
    a, b = _seed(repo)
    empty = repo.create_project("Empty")
    repo.delete_project(empty)
    assert repo.get_project(empty) is None
    with pytest.raises(ValueError):
        repo.delete_project(a)  # has leads, no instruction
    assert repo.count_leads({"project_id": a}) == 2
    with pytest.raises(ValueError):
        repo.delete_project(a, move_to=a)
    with pytest.raises(ValueError):
        repo.delete_project(a, move_to=999)
    with pytest.raises(ValueError):
        repo.delete_project(999)
    sid = repo.start_search("n", "c", a)
    cid = repo.create_campaign("camp", "email", project_id=a)
    repo.set_active_project_id(a)
    repo.upsert_lead({"name": "dup", "phone": "9893199370"}, b)  # A1's phone already in B -> merged on move
    repo.delete_project(a, move_to=b)
    assert repo.get_project(a) is None and repo.get_active_project_id() is None
    assert repo.count_leads({"project_id": b}) == 3 and repo.count_leads() == 3
    assert repo.list_searches(project_id=b)[0]["id"] == sid and repo.get_campaign(cid)["project_id"] == b
    # destructive path
    lid = repo.query_leads({"project_id": b})[0]["id"]
    repo.log_activity(lid, "note", "x")
    repo.add_queue_item(lid, "email", "hi", campaign_id=cid)
    repo.delete_project(b, delete_leads=True)
    assert repo.count_leads() == 0 and repo.list_searches() == [] and repo.get_campaign(cid) is None
    assert repo.get_activity(lid) == [] and repo.list_queue() == []


# ---------------- searches / campaigns ----------------

def test_searches_and_campaigns_per_project(repo):
    a, b = repo.create_project("A"), repo.create_project("B")
    repo.start_search("x", "y", a)
    repo.start_search("x", "z", b)
    repo.start_search("legacy", "call")
    assert len(repo.list_searches()) == 3 and len(repo.list_searches(project_id=a)) == 1
    c1 = repo.create_campaign("c1", "whatsapp", project_id=a)
    c2 = repo.create_campaign("c2", "email")
    assert [c["id"] for c in repo.list_campaigns(project_id=a)] == [c1] and len(repo.list_campaigns()) == 2
    repo.set_campaign_project(c2, b)
    assert repo.get_campaign(c2)["project_id"] == b
    repo.set_campaign_project(c1, b)  # only fills unset projects by default
    assert repo.get_campaign(c1)["project_id"] == a


def test_enqueue_stores_project_on_campaign(repo):
    a = repo.create_project("A")
    lid, _ = repo.upsert_lead({"name": "N", "phone": "9893199370"}, a)
    cid = repo.create_campaign("c", "whatsapp")
    res = outreach.enqueue(repo, [lid], "whatsapp", body="hi", sender={}, campaign_id=cid, project_id=a)
    assert res["queued"] == 1 and repo.get_campaign(cid)["project_id"] == a
    # old call signature still works
    l2, _ = repo.upsert_lead({"name": "M", "phone": "9893199371"}, a)
    assert outreach.enqueue(repo, [l2], "whatsapp", body="hi", sender={})["queued"] == 1


# ---------------- scraper ----------------

def test_scraper_saves_into_project_and_dedupes_per_project(repo):
    a, b = repo.create_project("A"), repo.create_project("B")
    repo.upsert_lead({"name": "Alpha", "place_url": U[0]}, b)  # scraped in B already: must NOT block project A
    d = FakeDriver(pages4(), U)
    r = mk(repo, d, project_id=a).run(["x"], ["y"])
    assert r["new"] == 4 and r["duplicates"] == 0
    assert repo.count_leads({"project_id": a}) == 4 and repo.count_leads({"project_id": b}) == 1
    assert repo.list_searches(project_id=a)[0]["new_count"] == 4
    d2 = FakeDriver(pages4(), U)
    r2 = mk(repo, d2, project_id=a).run(["x"], ["y"])
    assert r2["duplicates"] == 4 and r2["new"] == 0 and not any("place" in v for v in d2.visited[1:])


def test_scraper_without_project_uses_active_or_default(repo):
    a = repo.create_project("A")
    repo.set_active_project_id(a)
    mk(repo, FakeDriver(pages4(), U)).run(["x"], ["y"])
    assert repo.count_leads({"project_id": a}) == 4
    assert MapsScraper(repo).project_id is None


# ---------------- importer / exporter ----------------

def _csv(path):
    path.write_text("Name,Phone,City\nAlpha,98931 99370,Bhopal\nBeta,98931 99371,Indore\n", encoding="utf-8")
    return path


def test_import_csv_targets_project(repo, tmp_path):
    a, b = repo.create_project("A"), repo.create_project("B")
    p = _csv(tmp_path / "in.csv")
    assert importer.import_csv(p, repo, "91", project_id=a) == {"added": 2, "duplicate": 0, "invalid": 0}
    assert importer.import_csv(p, repo, "91", project_id=b)["added"] == 2  # other project: not duplicates
    assert importer.import_csv(p, repo, "91", project_id=a)["duplicate"] == 2
    assert repo.count_leads({"project_id": a}) == 2 and repo.count_leads({"project_id": b}) == 2
    repo.set_active_project_id(b)
    c = repo.create_project("C")
    repo.set_active_project_id(c)
    assert importer.import_csv(p, repo)["added"] == 2 and repo.count_leads({"project_id": c}) == 2


def test_import_xlsx_targets_project(repo, tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.append(["Title", "Phone"])
    wb.active.append(["Xl", "9893199370"])
    p = tmp_path / "x.xlsx"
    wb.save(p)
    a = repo.create_project("A")
    assert importer.import_xlsx(p, repo, project_id=a)["added"] == 1
    assert repo.count_leads({"project_id": a}) == 1


def test_legacy_import_project(repo, tmp_path):
    from .test_import_export import make_legacy
    legacy = tmp_path / "legacy.db"
    make_legacy(legacy)
    counts = importer.import_legacy_db(legacy, repo)
    assert counts["added"] == 3
    proj = [p for p in repo.list_projects() if p["name"] == "Legacy import"]
    assert len(proj) == 1 and proj[0]["lead_count"] == 3
    assert importer.import_legacy_db(legacy, repo)["duplicate"] == 3  # re-uses the same project
    assert len(repo.list_projects()) == 1
    a = repo.create_project("Target")
    assert importer.import_legacy_db(legacy, repo, project_id=a)["added"] == 3
    assert repo.count_leads({"project_id": a}) == 3 and len(repo.list_projects()) == 2


def test_export_project_filter_and_column(repo, tmp_path):
    a, b = _seed(repo)
    out = tmp_path / "o.csv"
    assert exporter.export_csv(out, repo=repo, project_id=a) == 2
    rows = list(csv.DictReader(open(out, encoding="utf-8-sig")))
    assert {r["project"] for r in rows} == {"A"} and "project" in exporter.EXPORT_COLUMNS
    assert exporter.export_csv(out, repo=repo) == 3
    assert exporter.export_csv(out, repo=repo, filters={"project_id": b}) == 1
    assert exporter.export_csv(out, rows=[{c: "" for c in exporter.EXPORT_COLUMNS if c != "project"}]) == 1
    assert exporter.export_xlsx(tmp_path / "o.xlsx", repo=repo, project_id=b) == 1
    from openpyxl import load_workbook
    ws = load_workbook(tmp_path / "o.xlsx").active
    hdr = [c.value for c in ws[1]]
    assert ws[2][hdr.index("project")].value == "B"
