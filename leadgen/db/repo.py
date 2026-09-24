import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

from .. import paths
from ..services.phone import normalize_phone
from ..services.scoring import DEFAULT_THRESHOLD, score_lead
from .connection import Database
from .migrations import migrate

PIPELINES = ("New", "Contacted", "Replied", "Won", "Lost")
STATUSES = ("new", "queued", "sent", "replied", "optout", "bad")
SCORES = ("High", "Medium", "Low")

LEAD_COLUMNS = (
    "place_url", "name", "phone", "phone_norm", "email", "website", "instagram", "address", "city", "niche",
    "rating", "reviews", "score", "pipeline", "status", "tags", "notes", "source", "consent",
    "created_at", "updated_at", "last_contacted",
)
UPDATABLE = frozenset(LEAD_COLUMNS) - {"created_at"}
SORTABLE = frozenset({
    "id", "name", "phone", "phone_norm", "email", "website", "city", "niche", "rating", "reviews", "score",
    "pipeline", "status", "source", "created_at", "updated_at", "last_contacted",
})
DISTINCT_COLUMNS = frozenset({"city", "niche", "score", "pipeline", "status", "source"})
BULK_FIELDS = frozenset({"pipeline", "score", "tags", "status"})
_ENUMS = {"pipeline": PIPELINES, "status": STATUSES, "score": SCORES}
_BLANK_FILL = ("place_url", "email", "website", "instagram", "address", "city", "niche", "source", "consent", "phone")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def clean_tags(tags: str | Sequence[str] | None) -> list[str]:
    if tags is None:
        return []
    parts = re.split(r"[,;]", tags) if isinstance(tags, str) else list(tags)
    seen: list[str] = []
    for p in parts:
        p = str(p).strip()
        if p and p.lower() not in (s.lower() for s in seen):
            seen.append(p)
    return seen


def _esc(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _like(term: str) -> str:
    return "%" + _esc(term) + "%"


class Repo:
    def __init__(self, db: Database | str | Path | None = None) -> None:
        if db is None:
            db = paths.db_path()
        self.db = db if isinstance(db, Database) else Database(db)
        migrate(self.db)

    def close(self) -> None:
        self.db.close()

    def _q(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        return self.db.conn().execute(sql, params).fetchall()

    def _one(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        return self.db.conn().execute(sql, params).fetchone()

    # ---- settings ----
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self._one("SELECT value FROM settings WHERE key = ?", (key,))
        return default if row is None else row["value"]

    def set_setting(self, key: str, value: Any) -> None:
        with self.db.transaction() as c:
            c.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )

    def all_settings(self) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self._q("SELECT key, value FROM settings")}

    # ---- leads ----
    def _country_code(self) -> str:
        return self.get_setting("default_country_code", "91") or "91"

    def _threshold(self) -> float:
        try:
            return float(self.get_setting("score_threshold", str(DEFAULT_THRESHOLD)))
        except (TypeError, ValueError):
            return DEFAULT_THRESHOLD

    def _prepare(self, data: dict[str, Any]) -> dict[str, Any]:
        d = {k: v for k, v in data.items() if k in LEAD_COLUMNS}
        for k in ("name", "phone", "email", "website", "instagram", "address", "city", "niche", "source", "consent"):
            if k in d:
                d[k] = "" if d[k] is None else str(d[k]).strip()
        if not d.get("place_url"):
            d["place_url"] = None
        if d.get("phone") and not d.get("phone_norm"):
            d["phone_norm"] = normalize_phone(d["phone"], self._country_code())
        d.setdefault("phone_norm", "")
        if "tags" in d:
            d["tags"] = ",".join(clean_tags(d["tags"]))
        for k, allowed in _ENUMS.items():
            if k in d and d[k] not in allowed:
                del d[k]
        return d

    def find_duplicate(self, d: dict[str, Any]) -> int | None:
        if d.get("phone_norm"):
            row = self._one("SELECT id FROM leads WHERE phone_norm = ?", (d["phone_norm"],))
            if row:
                return row["id"]
        if d.get("place_url"):
            row = self._one("SELECT id FROM leads WHERE place_url = ?", (d["place_url"],))
            if row:
                return row["id"]
        # name+city is only a fallback identity when the lead has no stronger key
        if not d.get("phone_norm") and not d.get("place_url") and d.get("name"):
            row = self._one(
                "SELECT id FROM leads WHERE LOWER(name) = LOWER(?) AND LOWER(city) = LOWER(?) LIMIT 1",
                (d["name"], d.get("city", "")),
            )
            if row:
                return row["id"]
        return None

    def place_url_exists(self, place_url: str) -> bool:
        if not place_url:
            return False
        return self._one("SELECT 1 FROM leads WHERE place_url = ?", (place_url,)) is not None

    def upsert_lead(self, data: dict[str, Any]) -> tuple[int, bool]:
        d = self._prepare(data)
        with self.db.transaction() as c:
            existing = self.find_duplicate(d)
            if existing is not None:
                self._fill_blanks(existing, d)
                return existing, False
            now = _now()
            d.setdefault("created_at", now)
            d["updated_at"] = now
            if "score" not in d:
                d["score"] = score_lead(d.get("rating"), d.get("website"), d.get("reviews"), self._threshold())
            cols = list(d)
            cur = c.execute(
                f"INSERT INTO leads({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [d[k] for k in cols],
            )
            return int(cur.lastrowid), True

    def _fill_blanks(self, lead_id: int, d: dict[str, Any]) -> None:
        cur = self.get_lead(lead_id)
        if cur is None:
            return
        upd: dict[str, Any] = {}
        for k in _BLANK_FILL:
            if not cur[k] and d.get(k):
                upd[k] = d[k]
        if not cur["phone_norm"] and d.get("phone_norm"):
            upd["phone_norm"] = d["phone_norm"]
        for k in ("rating", "reviews"):
            if cur[k] is None and d.get(k) is not None:
                upd[k] = d[k]
        if upd:
            upd["score"] = score_lead(
                upd.get("rating", cur["rating"]), upd.get("website", cur["website"]),
                upd.get("reviews", cur["reviews"]), self._threshold(),
            )
            self.update_lead(lead_id, upd)

    def get_lead(self, lead_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM leads WHERE id = ?", (lead_id,))

    def update_lead(self, lead_id: int, fields: dict[str, Any]) -> None:
        d = {k: v for k, v in fields.items() if k in UPDATABLE}
        if "phone" in d and "phone_norm" not in d:
            d["phone_norm"] = normalize_phone(d["phone"], self._country_code())
        if "tags" in d:
            d["tags"] = ",".join(clean_tags(d["tags"]))
        if "place_url" in d and not d["place_url"]:
            d["place_url"] = None
        for k, allowed in _ENUMS.items():
            if k in d and d[k] not in allowed:
                raise ValueError(f"invalid {k}: {d[k]}")
        if not d:
            return
        d["updated_at"] = _now()
        sets = ", ".join(f"{k} = ?" for k in d)
        with self.db.transaction() as c:
            c.execute(f"UPDATE leads SET {sets} WHERE id = ?", [*d.values(), lead_id])

    def delete_lead(self, lead_id: int) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM activity WHERE lead_id = ?", (lead_id,))
            c.execute("DELETE FROM outreach_queue WHERE lead_id = ?", (lead_id,))
            c.execute("DELETE FROM leads WHERE id = ?", (lead_id,))

    def _where(self, filters: dict[str, Any] | None) -> tuple[str, list[Any]]:
        f = filters or {}
        clauses: list[str] = []
        p: list[Any] = []
        text = (f.get("text") or "").strip()
        if text:
            like = _like(text)
            clauses.append(
                "(name LIKE ? ESCAPE '\\' OR phone LIKE ? ESCAPE '\\' OR phone_norm LIKE ? ESCAPE '\\' "
                "OR city LIKE ? ESCAPE '\\' OR niche LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\')"
            )
            p += [like] * 6
        for col in ("city", "niche", "score", "pipeline", "status"):
            v = f.get(col)
            if v not in (None, ""):
                if isinstance(v, (list, tuple, set)):
                    vals = list(v)
                    clauses.append(f"{col} IN ({', '.join('?' * len(vals))})" if vals else "0")
                    p += vals
                else:
                    clauses.append(f"{col} = ?")
                    p.append(v)
        if f.get("has_website") is not None:
            clauses.append("TRIM(website) != ''" if f["has_website"] else "TRIM(website) = ''")
        if f.get("has_phone") is not None:
            clauses.append("phone_norm != ''" if f["has_phone"] else "phone_norm = ''")
        if f.get("has_email") is not None:
            clauses.append("TRIM(email) != ''" if f["has_email"] else "TRIM(email) = ''")
        if f.get("min_rating") is not None:
            clauses.append("rating >= ?")
            p.append(float(f["min_rating"]))
        if f.get("max_rating") is not None:
            clauses.append("rating <= ?")
            p.append(float(f["max_rating"]))
        if f.get("tag"):
            clauses.append("(',' || LOWER(tags) || ',') LIKE ? ESCAPE '\\'")
            p.append("%," + _esc(str(f["tag"]).strip().lower()) + ",%")
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", p

    def query_leads(
        self, filters: dict[str, Any] | None = None, sort: str = "created_at", direction: str = "desc",
        limit: int = 100, offset: int = 0,
    ) -> list[sqlite3.Row]:
        where, p = self._where(filters)
        col = sort if sort in SORTABLE else "created_at"
        dirn = "ASC" if str(direction).lower() == "asc" else "DESC"
        # NULL ratings sort last regardless of direction
        sql = (f"SELECT * FROM leads{where} ORDER BY ({col} IS NULL), {col} {dirn}, id {dirn} LIMIT ? OFFSET ?")
        return self._q(sql, [*p, int(limit), int(offset)])

    def iter_leads(self, filters: dict[str, Any] | None = None, sort: str = "id", direction: str = "asc",
                   batch: int = 1000) -> Iterator[sqlite3.Row]:
        offset = 0
        while True:
            rows = self.query_leads(filters, sort, direction, batch, offset)
            if not rows:
                return
            yield from rows
            offset += len(rows)

    def count_leads(self, filters: dict[str, Any] | None = None) -> int:
        where, p = self._where(filters)
        return self._one(f"SELECT COUNT(*) AS n FROM leads{where}", p)["n"]

    def distinct_values(self, column: str) -> list[str]:
        if column not in DISTINCT_COLUMNS:
            raise ValueError(f"column not allowed: {column}")
        rows = self._q(f"SELECT DISTINCT {column} AS v FROM leads WHERE {column} != '' ORDER BY {column}")
        return [r["v"] for r in rows]

    def bulk_set(self, ids: Sequence[int], field: str, value: Any) -> int:
        if field not in BULK_FIELDS:
            raise ValueError(f"field not allowed: {field}")
        if field in _ENUMS and value not in _ENUMS[field]:
            raise ValueError(f"invalid {field}: {value}")
        if field == "tags":
            value = ",".join(clean_tags(value))
        ids = [int(i) for i in ids]
        n = 0
        with self.db.transaction() as c:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                n += c.execute(
                    f"UPDATE leads SET {field} = ?, updated_at = ? WHERE id IN ({', '.join('?' * len(chunk))})",
                    [value, _now(), *chunk],
                ).rowcount
        return n

    def add_tags(self, ids: Sequence[int], tags: str | Sequence[str]) -> None:
        new = clean_tags(tags)
        with self.db.transaction():
            for lead_id in ids:
                row = self.get_lead(int(lead_id))
                if row:
                    merged = clean_tags([*clean_tags(row["tags"]), *new])
                    self.update_lead(int(lead_id), {"tags": ",".join(merged)})

    def remove_tags(self, ids: Sequence[int], tags: str | Sequence[str]) -> None:
        drop = {t.lower() for t in clean_tags(tags)}
        with self.db.transaction():
            for lead_id in ids:
                row = self.get_lead(int(lead_id))
                if row:
                    kept = [t for t in clean_tags(row["tags"]) if t.lower() not in drop]
                    self.update_lead(int(lead_id), {"tags": ",".join(kept)})

    # ---- activity ----
    def log_activity(self, lead_id: int, kind: str, detail: str = "", ts: str | None = None) -> int:
        with self.db.transaction() as c:
            return int(c.execute(
                "INSERT INTO activity(lead_id, ts, kind, detail) VALUES (?, ?, ?, ?)",
                (lead_id, ts or _now(), kind, detail),
            ).lastrowid)

    def get_activity(self, lead_id: int) -> list[sqlite3.Row]:
        return self._q("SELECT * FROM activity WHERE lead_id = ? ORDER BY ts DESC, id DESC", (lead_id,))

    # ---- templates ----
    def add_template(self, name: str, channel: str, body: str, subject: str = "") -> int:
        with self.db.transaction() as c:
            return int(c.execute(
                "INSERT INTO templates(name, channel, subject, body) VALUES (?, ?, ?, ?)",
                (name, channel, subject, body),
            ).lastrowid)

    def get_template(self, template_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM templates WHERE id = ?", (template_id,))

    def list_templates(self, channel: str | None = None) -> list[sqlite3.Row]:
        if channel:
            return self._q("SELECT * FROM templates WHERE channel = ? ORDER BY name", (channel,))
        return self._q("SELECT * FROM templates ORDER BY name")

    def update_template(self, template_id: int, **fields: str) -> None:
        d = {k: v for k, v in fields.items() if k in ("name", "channel", "subject", "body")}
        if not d:
            return
        with self.db.transaction() as c:
            c.execute(f"UPDATE templates SET {', '.join(f'{k} = ?' for k in d)} WHERE id = ?",
                      [*d.values(), template_id])

    def delete_template(self, template_id: int) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM templates WHERE id = ?", (template_id,))

    # ---- suppression ----
    def add_suppression(self, phone: str | None = None, email: str | None = None, reason: str = "",
                        added_at: str | None = None) -> int | None:
        pn = normalize_phone(phone, self._country_code()) if phone else ""
        em = (email or "").strip().lower()
        if not pn and not em:
            return None
        with self.db.transaction() as c:
            if pn and self._one("SELECT 1 FROM suppression WHERE phone_norm = ?", (pn,)):
                return None
            if em and self._one("SELECT 1 FROM suppression WHERE email = ?", (em,)):
                return None
            return int(c.execute(
                "INSERT INTO suppression(phone_norm, email, reason, added_at) VALUES (?, ?, ?, ?)",
                (pn, em, reason, added_at or _now()),
            ).lastrowid)

    def remove_suppression(self, suppression_id: int) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM suppression WHERE id = ?", (suppression_id,))

    def list_suppression(self) -> list[sqlite3.Row]:
        return self._q("SELECT * FROM suppression ORDER BY added_at DESC, id DESC")

    def is_suppressed(self, phone_norm: str | None = None, email: str | None = None) -> bool:
        if phone_norm and self._one("SELECT 1 FROM suppression WHERE phone_norm = ?", (phone_norm,)):
            return True
        em = (email or "").strip().lower()
        return bool(em and self._one("SELECT 1 FROM suppression WHERE email = ?", (em,)))

    # ---- outreach queue ----
    def add_queue_item(self, lead_id: int, channel: str, body: str, subject: str = "",
                       template_id: int | None = None, scheduled_at: str | None = None,
                       campaign_id: int | None = None) -> int:
        with self.db.transaction() as c:
            return int(c.execute(
                "INSERT INTO outreach_queue(lead_id, channel, template_id, body, subject, scheduled_at, status, "
                "campaign_id) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)",
                (lead_id, channel, template_id, body or "", subject or "", scheduled_at, campaign_id),
            ).lastrowid)

    def get_queue_item(self, item_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM outreach_queue WHERE id = ?", (item_id,))

    def list_queue(self, channel: str | None = None, status: str | Sequence[str] | None = None,
                   campaign_id: int | None = None, limit: int = 200, offset: int = 0) -> list[sqlite3.Row]:
        clauses, p = self._queue_where(channel, status, campaign_id)
        return self._q(
            f"SELECT * FROM outreach_queue{clauses} ORDER BY (scheduled_at IS NOT NULL), scheduled_at, id "
            "LIMIT ? OFFSET ?", [*p, int(limit), int(offset)])

    @staticmethod
    def _queue_where(channel: str | None, status: str | Sequence[str] | None,
                     campaign_id: int | None) -> tuple[str, list[Any]]:
        cl: list[str] = []
        p: list[Any] = []
        if channel:
            cl.append("channel = ?")
            p.append(channel)
        if status:
            sts = [status] if isinstance(status, str) else list(status)
            cl.append(f"status IN ({', '.join('?' * len(sts))})")
            p += sts
        if campaign_id is not None:
            cl.append("campaign_id = ?")
            p.append(campaign_id)
        return (" WHERE " + " AND ".join(cl)) if cl else "", p

    def queue_counts(self, channel: str | None = None, campaign_id: int | None = None) -> dict[str, int]:
        where, p = self._queue_where(channel, None, campaign_id)
        return {r["status"]: r["n"] for r in
                self._q(f"SELECT status, COUNT(*) AS n FROM outreach_queue{where} GROUP BY status", p)}

    def next_due_queue_item(self, channel: str, now: str) -> sqlite3.Row | None:
        """Oldest pending item that is due (scheduled_at NULL = as soon as possible)."""
        return self._one(
            "SELECT * FROM outreach_queue WHERE channel = ? AND status = 'pending' "
            "AND (scheduled_at IS NULL OR scheduled_at <= ?) "
            "ORDER BY (scheduled_at IS NOT NULL), scheduled_at, id LIMIT 1", (channel, now))

    def next_scheduled_at(self, channel: str) -> str | None:
        row = self._one("SELECT MIN(scheduled_at) AS s FROM outreach_queue WHERE channel = ? AND status = 'pending'",
                        (channel,))
        return row["s"] if row else None

    def claim_queue_item(self, item_id: int) -> bool:
        """Atomically move pending -> sending. False if someone else changed it first."""
        with self.db.transaction() as c:
            return c.execute("UPDATE outreach_queue SET status = 'sending' WHERE id = ? AND status = 'pending'",
                             (item_id,)).rowcount == 1

    def set_queue_status(self, item_id: int, status: str, error: str = "", sent_at: str | None = None) -> None:
        with self.db.transaction() as c:
            c.execute("UPDATE outreach_queue SET status = ?, error = ?, sent_at = COALESCE(?, sent_at) WHERE id = ?",
                      (status, error or "", sent_at, item_id))

    def has_queue_item(self, lead_id: int, channel: str, statuses: Sequence[str] = ("pending", "sending", "sent"),
                       exclude_id: int | None = None) -> bool:
        sts = list(statuses)
        sql = (f"SELECT 1 FROM outreach_queue WHERE lead_id = ? AND channel = ? "
               f"AND status IN ({', '.join('?' * len(sts))})")
        p: list[Any] = [lead_id, channel, *sts]
        if exclude_id is not None:
            sql += " AND id != ?"
            p.append(exclude_id)
        return self._one(sql + " LIMIT 1", p) is not None

    def lead_sent_since(self, lead_id: int, channel: str, since: str) -> bool:
        return self._one(
            "SELECT 1 FROM outreach_queue WHERE lead_id = ? AND channel = ? AND status = 'sent' AND sent_at >= ? "
            "LIMIT 1", (lead_id, channel, since)) is not None

    def count_sent_between(self, channel: str, start: str, end: str) -> int:
        return self._one(
            "SELECT COUNT(*) AS n FROM outreach_queue WHERE channel = ? AND status = 'sent' "
            "AND sent_at >= ? AND sent_at < ?", (channel, start, end))["n"]

    def sent_hours(self, channel: str, before: str) -> list[str]:
        """Distinct 'YYYY-MM-DD HH' (UTC) buckets with a sent item before `before` - for warm-up day counting."""
        return [r["h"] for r in self._q(
            "SELECT DISTINCT substr(sent_at, 1, 13) AS h FROM outreach_queue WHERE channel = ? AND status = 'sent' "
            "AND sent_at IS NOT NULL AND sent_at < ? ORDER BY h", (channel, before))]

    def last_sent_at(self, channel: str) -> str | None:
        row = self._one("SELECT MAX(sent_at) AS s FROM outreach_queue WHERE channel = ? AND status = 'sent'",
                        (channel,))
        return row["s"] if row else None

    def fail_stale_sending(self, channel: str, error: str) -> int:
        """Items left in 'sending' by a crash are failed (never retried blindly: that could double-send)."""
        with self.db.transaction() as c:
            return c.execute("UPDATE outreach_queue SET status = 'failed', error = ? "
                             "WHERE channel = ? AND status = 'sending'", (error, channel)).rowcount

    def skip_pending_for_lead(self, lead_id: int, reason: str) -> int:
        with self.db.transaction() as c:
            return c.execute("UPDATE outreach_queue SET status = 'skipped', error = ? "
                             "WHERE lead_id = ? AND status = 'pending'", (reason, lead_id)).rowcount

    def cancel_pending(self, channel: str | None = None, campaign_id: int | None = None,
                       reason: str = "cancelled") -> int:
        where, p = self._queue_where(channel, "pending", campaign_id)
        with self.db.transaction() as c:
            return c.execute(f"UPDATE outreach_queue SET status = 'skipped', error = ?{where}",
                             [reason, *p]).rowcount

    # ---- saved views ----
    def add_saved_view(self, name: str, filters: dict[str, Any]) -> int:
        with self.db.transaction() as c:
            return int(c.execute("INSERT INTO saved_views(name, filters_json) VALUES (?, ?)",
                                 (name, json.dumps(filters))).lastrowid)

    def list_saved_views(self) -> list[dict[str, Any]]:
        return [{"id": r["id"], "name": r["name"], "filters": json.loads(r["filters_json"])}
                for r in self._q("SELECT * FROM saved_views ORDER BY name")]

    def update_saved_view(self, view_id: int, name: str | None = None, filters: dict[str, Any] | None = None) -> None:
        with self.db.transaction() as c:
            if name is not None:
                c.execute("UPDATE saved_views SET name = ? WHERE id = ?", (name, view_id))
            if filters is not None:
                c.execute("UPDATE saved_views SET filters_json = ? WHERE id = ?", (json.dumps(filters), view_id))

    def delete_saved_view(self, view_id: int) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM saved_views WHERE id = ?", (view_id,))

    # ---- searches ----
    def start_search(self, niche: str, city: str) -> int:
        with self.db.transaction() as c:
            return int(c.execute(
                "INSERT INTO searches(niche, city, started_at, status) VALUES (?, ?, ?, 'running')",
                (niche, city, _now()),
            ).lastrowid)

    def finish_search(self, search_id: int, found: int, new_count: int, status: str = "done") -> None:
        with self.db.transaction() as c:
            c.execute(
                "UPDATE searches SET finished_at = ?, found = ?, new_count = ?, status = ? WHERE id = ?",
                (_now(), found, new_count, status, search_id),
            )

    def list_searches(self, limit: int = 50) -> list[sqlite3.Row]:
        return self._q("SELECT * FROM searches ORDER BY id DESC LIMIT ?", (int(limit),))

    # ---- stats / backup ----
    def stats(self) -> dict[str, Any]:
        total = self._one("SELECT COUNT(*) AS n FROM leads")["n"]
        new_7d = self._one("SELECT COUNT(*) AS n FROM leads WHERE created_at >= datetime('now', '-7 days')")["n"]
        return {
            "total": total,
            "new_7d": new_7d,
            "by_score": {r["score"]: r["n"] for r in self._q("SELECT score, COUNT(*) AS n FROM leads GROUP BY score")},
            "by_pipeline": {r["pipeline"]: r["n"] for r in
                            self._q("SELECT pipeline, COUNT(*) AS n FROM leads GROUP BY pipeline")},
            "top_cities": [(r["city"], r["n"]) for r in self._q(
                "SELECT city, COUNT(*) AS n FROM leads WHERE city != '' GROUP BY city "
                "ORDER BY n DESC, city LIMIT 10")],
            "per_day": [(r["d"], r["n"]) for r in self._q(
                "SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS n FROM leads "
                "WHERE created_at >= datetime('now', '-30 days') GROUP BY d ORDER BY d")],
        }

    def backup_db(self) -> Path:
        dest = paths.backups_dir() / f"leadgen-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.db"
        out = sqlite3.connect(dest)
        try:
            self.db.conn().backup(out)
        finally:
            out.close()
        return dest
