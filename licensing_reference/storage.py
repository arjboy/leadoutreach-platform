"""Minimal SQLite storage for the reference server (NOT for production)."""
from __future__ import annotations

import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS licenses(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key_hash TEXT NOT NULL UNIQUE,
  plan TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'unused',
  redeem_by INTEGER,
  created_at INTEGER NOT NULL,
  activated_at INTEGER,
  expires_at INTEGER,
  machine_hash TEXT,
  machine_parts_json TEXT,
  activation_count INTEGER NOT NULL DEFAULT 0,
  last_seen_at INTEGER,
  last_ip TEXT,
  stats_opt_in INTEGER NOT NULL DEFAULT 0,
  usage_json TEXT,
  notes TEXT,
  transfers_remaining INTEGER NOT NULL DEFAULT 1,
  transfers_used INTEGER NOT NULL DEFAULT 0,
  term_seconds INTEGER,
  entitlements_json TEXT,
  plan_name TEXT
);
CREATE TABLE IF NOT EXISTS activation_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  license_id INTEGER, ts INTEGER NOT NULL, event TEXT NOT NULL,
  machine_hash TEXT, ip TEXT, app_version TEXT, result TEXT
);
CREATE TABLE IF NOT EXISTS failures(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ident TEXT NOT NULL, ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_fail ON failures(ident, ts);
CREATE TABLE IF NOT EXISTS announcements(
  id TEXT PRIMARY KEY, title TEXT, body TEXT, level TEXT, url TEXT,
  starts_at INTEGER, expires_at INTEGER, min_version TEXT, max_version TEXT, plan TEXT
);
CREATE TABLE IF NOT EXISTS release(
  id INTEGER PRIMARY KEY CHECK (id = 1),
  latest_version TEXT, min_supported TEXT, download_url TEXT, notes TEXT, mandatory INTEGER, enforce_after INTEGER
);
"""

LICENSE_COLS = ("key_hash plan status redeem_by created_at activated_at expires_at machine_hash "
                "machine_parts_json activation_count last_seen_at last_ip stats_opt_in usage_json notes").split()


class Storage:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._db.executescript(SCHEMA)
        cols = {r["name"] for r in self._db.execute("PRAGMA table_info(licenses)").fetchall()}
        if "transfers_remaining" not in cols:  # databases created before deregistration existed
            self._db.execute("ALTER TABLE licenses ADD COLUMN transfers_remaining INTEGER NOT NULL DEFAULT 1")
            self._db.execute("ALTER TABLE licenses ADD COLUMN transfers_used INTEGER NOT NULL DEFAULT 0")
            self._db.execute("UPDATE licenses SET transfers_remaining = 0 WHERE plan = 'week'")

        if "term_seconds" not in cols:  # databases created before custom terms existed
            self._db.execute("ALTER TABLE licenses ADD COLUMN term_seconds INTEGER")

        if "entitlements_json" not in cols:  # databases created before entitlements existed (they read as unlimited)
            self._db.execute("ALTER TABLE licenses ADD COLUMN entitlements_json TEXT")
            self._db.execute("ALTER TABLE licenses ADD COLUMN plan_name TEXT")
        rcols = {r["name"] for r in self._db.execute("PRAGMA table_info(release)").fetchall()}
        if "enforce_after" not in rcols:
            self._db.execute("ALTER TABLE release ADD COLUMN enforce_after INTEGER")

    def close(self):
        self._db.close()

    def q(self, sql: str, args=()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        r = self.q(sql, args)
        return r[0] if r else None

    def x(self, sql: str, args=()) -> int:
        """Execute a write; returns rowcount."""
        with self._lock:
            return self._db.execute(sql, args).rowcount

    def insert_license(self, key_hash, plan, redeem_by, notes, now, transfers=None, term_seconds=None,
                       entitlements_json=None, plan_name=None) -> int:
        if transfers is None:
            transfers = 0 if plan == "week" or (term_seconds is not None and term_seconds <= 30 * 86400) else 1
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO licenses(key_hash,plan,status,redeem_by,created_at,notes,transfers_remaining,term_seconds,"
                "entitlements_json,plan_name) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (key_hash, plan, "unused", redeem_by, now, notes, transfers, term_seconds, entitlements_json, plan_name))
            return cur.lastrowid

    def log(self, license_id, ts, event, machine_hash, ip, app_version, result):
        self.x("INSERT INTO activation_log(license_id,ts,event,machine_hash,ip,app_version,result) "
               "VALUES(?,?,?,?,?,?,?)", (license_id, ts, event, machine_hash, ip, app_version, result))

    def add_failure(self, ident, ts):
        self.x("INSERT INTO failures(ident,ts) VALUES(?,?)", (ident, ts))

    def count_failures(self, ident, since) -> int:
        return self.one("SELECT COUNT(*) AS n FROM failures WHERE ident=? AND ts>=?", (ident, since))["n"]
