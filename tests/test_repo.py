import pytest

from leadgen.db.repo import Repo


def mk(repo, name, phone, **kw):
    return repo.upsert_lead({"name": name, "phone": phone, **kw})[0]


def seed(repo):
    mk(repo, "Alpha Studio", "9000000001", city="Bhopal", niche="photographer", rating=4.8, website="a.com",
       tags="vip,wedding", email="a@a.com")
    mk(repo, "Beta Films", "9000000002", city="Indore", niche="videographer", rating=4.2)
    mk(repo, "Gamma_100%", "9000000003", city="Bhopal", niche="photographer")
    mk(repo, "Delta", "", city="Delhi", pipeline="Won")


def test_upsert_and_dedupe_order(repo):
    a, created = repo.upsert_lead({"name": "Alpha", "phone": "098931 99370", "city": "Bhopal"})
    assert created and repo.get_lead(a)["phone_norm"] == "919893199370"
    b, created = repo.upsert_lead({"name": "Other name", "phone": "+91 98931 99370"})
    assert (b, created) == (a, False)
    c, created = repo.upsert_lead({"name": "Maps", "place_url": "https://maps/x"})
    assert created
    d, created = repo.upsert_lead({"name": "Maps 2", "place_url": "https://maps/x", "phone": "9000000001"})
    assert (d, created) == (c, False)
    assert repo.get_lead(c)["phone_norm"] == "919000000001"
    e, created = repo.upsert_lead({"name": "Shop", "city": "Indore"})
    assert created
    f, created = repo.upsert_lead({"name": "SHOP", "city": "indore"})
    assert (f, created) == (e, False)
    g, created = repo.upsert_lead({"name": "Shop", "city": "Indore", "phone": "9000000002"})
    assert created and g != e


def test_fill_blanks_does_not_overwrite(repo):
    a = mk(repo, "A", "9893199370", website="a.com", city="Bhopal")
    repo.upsert_lead({"name": "A", "phone": "9893199370", "website": "b.com", "email": "a@a.com", "rating": 3.5})
    row = repo.get_lead(a)
    assert row["website"] == "a.com" and row["email"] == "a@a.com" and row["rating"] == 3.5


def test_null_rating_stays_null_and_scores_high(repo):
    a = mk(repo, "A", "9893199370")
    row = repo.get_lead(a)
    assert row["rating"] is None and row["reviews"] is None and row["score"] == "High"


def test_update_delete(repo):
    a = mk(repo, "A", "9893199370")
    repo.log_activity(a, "note", "hello")
    repo.db.conn().execute("INSERT INTO outreach_queue(lead_id, channel) VALUES (?, 'email')", (a,))
    repo.update_lead(a, {"phone": "9893199371", "pipeline": "Won", "notes": "x", "bogus": "y"})
    row = repo.get_lead(a)
    assert row["phone_norm"] == "919893199371" and row["pipeline"] == "Won" and row["notes"] == "x"
    with pytest.raises(ValueError):
        repo.update_lead(a, {"pipeline": "Nope"})
    repo.delete_lead(a)
    assert repo.get_lead(a) is None
    assert repo.get_activity(a) == []
    assert repo.db.conn().execute("SELECT COUNT(*) FROM outreach_queue").fetchone()[0] == 0


def test_filters(repo):
    seed(repo)
    assert repo.count_leads() == 4
    assert repo.count_leads({"text": "alpha"}) == 1
    assert repo.count_leads({"text": "9000000002"}) == 1
    assert repo.count_leads({"text": "photographer"}) == 2
    assert repo.count_leads({"text": "100%"}) == 1
    assert repo.count_leads({"text": "%"}) == 1
    assert repo.count_leads({"city": "Bhopal"}) == 2
    assert repo.count_leads({"niche": "videographer"}) == 1
    assert repo.count_leads({"score": "Low"}) == 1
    assert repo.count_leads({"score": ["Low", "High"]}) == 3
    assert repo.count_leads({"pipeline": "Won"}) == 1
    assert repo.count_leads({"status": "new"}) == 4
    assert repo.count_leads({"has_website": True}) == 1
    assert repo.count_leads({"has_website": False}) == 3
    assert repo.count_leads({"has_phone": False}) == 1
    assert repo.count_leads({"has_email": True}) == 1
    assert repo.count_leads({"min_rating": 4.5}) == 1
    assert repo.count_leads({"max_rating": 4.5}) == 1
    assert repo.count_leads({"tag": "VIP"}) == 1
    assert repo.count_leads({"tag": "vi"}) == 0
    assert repo.count_leads({"city": "Bhopal", "has_website": False}) == 1


def test_sort_pagination_and_null_rating_last(repo):
    seed(repo)
    names = [r["name"] for r in repo.query_leads(sort="rating", direction="desc")]
    assert names[:2] == ["Alpha Studio", "Beta Films"]
    names = [r["name"] for r in repo.query_leads(sort="rating", direction="asc")]
    assert names[:2] == ["Beta Films", "Alpha Studio"]
    assert len(repo.query_leads(limit=2, offset=0)) == 2
    assert len(repo.query_leads(limit=2, offset=3)) == 1
    assert repo.query_leads(sort="name", direction="asc")[0]["name"] == "Alpha Studio"


def test_injection_is_inert(repo):
    seed(repo)
    rows = repo.query_leads(sort="name; DROP TABLE leads; --", direction="desc; DROP TABLE leads")
    assert len(rows) == 4
    assert len(repo.query_leads(sort="(SELECT 1)", direction="asc")) == 4
    for k in ("text", "city", "niche", "score", "pipeline", "status", "tag"):
        assert repo.count_leads({k: "' OR 1=1; DROP TABLE leads; --"}) == 0
    assert repo.count_leads() == 4
    with pytest.raises(ValueError):
        repo.distinct_values("name; DROP TABLE leads")
    with pytest.raises(ValueError):
        repo.bulk_set([1], "name", "x")
    with pytest.raises(ValueError):
        repo.bulk_set([1], "pipeline", "'; DROP TABLE leads;--")


def test_distinct_bulk_tags(repo):
    seed(repo)
    assert repo.distinct_values("city") == ["Bhopal", "Delhi", "Indore"]
    ids = [r["id"] for r in repo.query_leads(limit=10)]
    assert repo.bulk_set(ids, "pipeline", "Contacted") == 4
    assert repo.count_leads({"pipeline": "Contacted"}) == 4
    repo.bulk_set(ids[:2], "status", "queued")
    repo.bulk_set(ids[:1], "score", "Low")
    repo.bulk_set(ids, "tags", "x")
    repo.add_tags(ids, ["y", "X"])
    assert repo.get_lead(ids[0])["tags"] == "x,y"
    repo.remove_tags(ids[:1], "x")
    assert repo.get_lead(ids[0])["tags"] == "y"
    assert repo.count_leads({"tag": "x"}) == 3


def test_templates_views_searches_settings(repo):
    t = repo.add_template("Intro", "email", "Hi {name}", subject="Hello")
    repo.update_template(t, body="Hey {name}")
    assert repo.get_template(t)["body"] == "Hey {name}"
    assert len(repo.list_templates("email")) == 1 and repo.list_templates("whatsapp") == []
    repo.delete_template(t)
    assert repo.list_templates() == []

    v = repo.add_saved_view("Hot", {"score": "High"})
    assert repo.list_saved_views() == [{"id": v, "name": "Hot", "filters": {"score": "High"}}]
    repo.update_saved_view(v, name="Hotter", filters={"score": "Low"})
    assert repo.list_saved_views()[0]["name"] == "Hotter"
    repo.delete_saved_view(v)
    assert repo.list_saved_views() == []

    s = repo.start_search("photographer", "Bhopal")
    repo.finish_search(s, 10, 4)
    row = repo.list_searches()[0]
    assert (row["found"], row["new_count"], row["status"]) == (10, 4, "done") and row["finished_at"]

    assert repo.get_setting("k") is None and repo.get_setting("k", "d") == "d"
    repo.set_setting("k", 5)
    repo.set_setting("k", 6)
    assert repo.get_setting("k") == "6"


def test_settings_country_code_used(repo):
    repo.set_setting("default_country_code", "1")
    a = mk(repo, "US", "415 555 2671")
    assert repo.get_lead(a)["phone_norm"] == "14155552671"


def test_suppression(repo):
    sid = repo.add_suppression(phone="098931 99370", reason="stop")
    assert sid
    assert repo.add_suppression(phone="+919893199370") is None
    assert repo.add_suppression(email=" X@Y.com ")
    assert repo.add_suppression() is None
    assert repo.is_suppressed(phone_norm="919893199370")
    assert repo.is_suppressed(email="x@y.COM")
    assert not repo.is_suppressed(phone_norm="919000000000", email="z@z.com")
    assert not repo.is_suppressed()
    assert len(repo.list_suppression()) == 2
    repo.remove_suppression(sid)
    assert not repo.is_suppressed(phone_norm="919893199370")


def test_stats(repo):
    seed(repo)
    s = repo.stats()
    assert s["total"] == 4 and s["new_7d"] == 4
    assert s["by_score"] == {"Low": 1, "Medium": 1, "High": 2}
    assert s["by_pipeline"] == {"New": 3, "Won": 1}
    assert s["top_cities"][0] == ("Bhopal", 2)
    assert sum(n for _, n in s["per_day"]) == 4
    mk(repo, "Old", "9111111111", created_at="2020-01-01 00:00:00")
    s = repo.stats()
    assert s["total"] == 5 and s["new_7d"] == 4 and sum(n for _, n in s["per_day"]) == 4


def test_backup(repo, data_dir):
    seed(repo)
    dest = repo.backup_db()
    assert dest.parent == data_dir / "backups" and dest.exists()
    b = Repo(dest)
    assert b.count_leads() == 4
    b.close()
