import sqlite3
import threading

import pytest

from leadgen import paths
from leadgen.db.connection import Database
from leadgen.db.migrations import current_version, migrate
from leadgen.db.repo import Repo


def test_paths_env_and_dirs(data_dir):
    assert paths.data_dir() == data_dir
    assert paths.db_path() == data_dir / "leadgen.db"
    for fn in (paths.logs_dir, paths.exports_dir, paths.backups_dir, paths.wa_accounts_dir):
        assert fn().is_dir()


def test_paths_frozen(monkeypatch, tmp_path):
    monkeypatch.delenv("LEADGEN_DATA_DIR")
    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys.executable", str(tmp_path / "LeadGen.exe"))
    assert paths.data_dir() == tmp_path / "data"


def test_paths_dev(monkeypatch):
    monkeypatch.delenv("LEADGEN_DATA_DIR")
    monkeypatch.delattr("sys.frozen", raising=False)
    monkeypatch.setattr(paths.Path, "mkdir", lambda *a, **k: None)
    assert paths.data_dir() == paths.Path(paths.__file__).resolve().parent.parent / "data"


def test_migrations_idempotent(data_dir):
    db = Database(paths.db_path())
    assert migrate(db) == 3
    assert migrate(db) == 3
    assert current_version(db) == 3
    assert db.conn().execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 3
    Repo(db)
    names = {r[0] for r in db.conn().execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"leads", "activity", "templates", "suppression", "searches", "outreach_queue", "campaigns",
            "settings", "saved_views", "schema_version", "projects"} <= names


def test_pragmas(repo):
    c = repo.db.conn()
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_transaction_rollback_and_nesting(repo):
    with pytest.raises(RuntimeError):
        with repo.db.transaction():
            repo.upsert_lead({"name": "X", "phone": "9893199370"})
            raise RuntimeError
    assert repo.count_leads() == 0
    with repo.db.transaction():
        with repo.db.transaction():
            repo.upsert_lead({"name": "X", "phone": "9893199370"})
    assert repo.count_leads() == 1


def test_thread_local_connections(repo):
    repo.upsert_lead({"name": "X", "phone": "9893199370"})
    out = []
    t = threading.Thread(target=lambda: out.append(repo.count_leads()))
    t.start()
    t.join()
    assert out == [1]


def test_unique_indexes(repo):
    lid, _ = repo.upsert_lead({"name": "X", "phone": "9893199370", "place_url": "u"})
    pid = repo.get_lead(lid)["project_id"]  # uniqueness is per project (see test_projects.py)
    with pytest.raises(sqlite3.IntegrityError):
        repo.db.conn().execute(
            "INSERT INTO leads(name, phone_norm, project_id, created_at, updated_at) "
            "VALUES ('Y','919893199370',?,'t','t')", (pid,))
    with pytest.raises(sqlite3.IntegrityError):
        repo.db.conn().execute(
            "INSERT INTO leads(name, place_url, project_id, created_at, updated_at) VALUES ('Y','u',?,'t','t')",
            (pid,))
    c = repo.db.conn()
    c.execute("INSERT INTO leads(name, created_at, updated_at) VALUES ('P','t','t')")
    c.execute("INSERT INTO leads(name, created_at, updated_at) VALUES ('Q','t','t')")
