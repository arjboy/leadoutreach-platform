import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

from .. import entitlements as ents, paths
from ..services.phone import normalize_phone
from ..services.scoring import DEFAULT_THRESHOLD, score_lead
from .connection import Database
from .migrations import PROJECT_PALETTE, migrate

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
SORT_SQL = {c: f"leads.{c}" for c in SORTABLE} | {"project_name": "p.name", "project": "p.name"}
DISTINCT_COLUMNS = frozenset({"city", "niche", "score", "pipeline", "status", "source"})
PROJECT_STATUSES = ("active", "archived")
PROJECT_UPDATABLE = frozenset({"name", "client", "description", "color", "status"})
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_LEAD_FROM = "FROM leads LEFT JOIN projects p ON p.id = leads.project_id"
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

    # ---- projects ----
    _PROJECT_SELECT = (
        "SELECT p.*, COUNT(l.id) AS lead_count, "
        "COALESCE(SUM(l.created_at >= datetime('now', '-7 days')), 0) AS new_7d, "
        "COALESCE(SUM(l.score = 'High'), 0) AS high_count, "
        "COALESCE(MAX(l.updated_at), p.created_at) AS last_activity "
        "FROM projects p LEFT JOIN leads l ON l.project_id = p.id"
    )

    def _project_name_taken(self, name: str, exclude_id: int | None = None) -> bool:
        row = self._one("SELECT id FROM projects WHERE name = ? COLLATE NOCASE", (name,))
        return row is not None and row["id"] != exclude_id

    @staticmethod
    def _check_color(color: str) -> str:
        if not isinstance(color, str) or not _HEX_COLOR.match(color.strip()):
            raise ValueError(f"invalid colour (expected #RRGGBB): {color!r}")
        return color.strip().upper()

    def _next_color(self) -> str:
        used = {r["color"].upper() for r in self._q("SELECT color FROM projects")}
        for col in PROJECT_PALETTE:
            if col not in used:
                return col
        return PROJECT_PALETTE[len(used) % len(PROJECT_PALETTE)]

    def create_project(self, name: str, client: str = "", description: str = "", color: str | None = None,
                       _enforce_plan: bool = True) -> int:
        name = (name or "").strip()
        if not name:
            raise ValueError("project name is required")
        with self.db.transaction() as c:
            if _enforce_plan:
                lim = ents.current().limit("projects")
                if lim is not None and self._one("SELECT COUNT(*) AS n FROM projects")["n"] >= lim:
                    raise ents.PlanLimitError(ents.project_limit_message(lim), "plan_limit:projects")
            if self._project_name_taken(name):
                raise ValueError(f"A project named '{name}' already exists")
            col = self._check_color(color) if color else self._next_color()
            return int(c.execute(
                "INSERT INTO projects(name, client, description, color, status, created_at) "
                "VALUES (?, ?, ?, ?, 'active', ?)",
                (name, (client or "").strip(), (description or "").strip(), col, _now()),
            ).lastrowid)

    def list_projects(self, include_archived: bool = False) -> list[sqlite3.Row]:
        where = "" if include_archived else " WHERE p.status = 'active'"
        return self._q(f"{self._PROJECT_SELECT}{where} GROUP BY p.id ORDER BY (p.status = 'archived'), p.id")

    def get_project(self, project_id: int) -> sqlite3.Row | None:
        return self._one(f"{self._PROJECT_SELECT} WHERE p.id = ? GROUP BY p.id", (project_id,))

    def update_project(self, project_id: int, **fields: Any) -> None:
        bad = set(fields) - PROJECT_UPDATABLE
        if bad:
            raise ValueError(f"fields not allowed: {', '.join(sorted(bad))}")
        d = dict(fields)
        with self.db.transaction() as c:
            if self._one("SELECT 1 FROM projects WHERE id = ?", (project_id,)) is None:
                raise ValueError(f"project {project_id} not found")
            if "name" in d:
                d["name"] = (d["name"] or "").strip()
                if not d["name"]:
                    raise ValueError("project name is required")
                if self._project_name_taken(d["name"], project_id):
                    raise ValueError(f"A project named '{d['name']}' already exists")
            if "color" in d:
                d["color"] = self._check_color(d["color"])
            if "status" in d and d["status"] not in PROJECT_STATUSES:
                raise ValueError(f"invalid status: {d['status']}")
            for k in ("client", "description"):
                if k in d:
                    d[k] = (d[k] or "").strip()
            if not d:
                return
            c.execute(f"UPDATE projects SET {', '.join(f'{k} = ?' for k in d)} WHERE id = ?",
                      [*d.values(), project_id])
            if d.get("status") == "archived" and self.get_active_project_id() == project_id:
                self.set_active_project_id(None)

    def archive_project(self, project_id: int) -> None:
        self.update_project(project_id, status="archived")

    def unarchive_project(self, project_id: int) -> None:
        self.update_project(project_id, status="active")

    def ensure_default_project(self) -> int:
        """Id of the first active (else any) project; creates "My first project" only when none exists."""
        with self.db.transaction():
            row = self._one("SELECT id FROM projects ORDER BY (status = 'archived'), id LIMIT 1")
            if row:
                return int(row["id"])
            return self.create_project("My first project", _enforce_plan=False)   # the app always needs one

    def get_active_project_id(self) -> int | None:
        raw = self.get_setting("active_project_id", "") or ""
        try:
            pid = int(raw)
        except ValueError:
            return None
        return pid if self._one("SELECT 1 FROM projects WHERE id = ?", (pid,)) else None

    def set_active_project_id(self, project_id: int | None) -> None:
        """None = the "All projects" view."""
        if project_id is not None:
            project_id = int(project_id)
            if self._one("SELECT 1 FROM projects WHERE id = ?", (project_id,)) is None:
                raise ValueError(f"project {project_id} not found")
        self.set_setting("active_project_id", "" if project_id is None else project_id)

    def _require_project(self, project_id: int) -> sqlite3.Row:
        row = self._one("SELECT * FROM projects WHERE id = ?", (project_id,))
        if row is None:
            raise ValueError(f"project {project_id} not found")
        return row

    def _move_one(self, lead: sqlite3.Row, target: sqlite3.Row) -> str:
        """Re-home one lead. Returns 'unchanged', 'moved' or 'merged' (an equivalent lead already exists in the
        target: its blanks/tags/notes are filled, history and queue are re-pointed, the source row is removed)."""
        if lead["project_id"] == target["id"]:
            return "unchanged"
        src_name = self._one("SELECT name FROM projects WHERE id = ?", (lead["project_id"],))
        src_name = src_name["name"] if src_name else "no project"
        dup = self.find_duplicate(dict(lead), target["id"])
        if dup is None:
            with self.db.transaction() as c:
                c.execute("UPDATE leads SET project_id = ?, updated_at = ? WHERE id = ?",
                          (target["id"], _now(), lead["id"]))
                self.log_activity(lead["id"], "moved", f"Moved from {src_name} to {target['name']}")
            return "moved"
        with self.db.transaction() as c:
            self._fill_blanks(dup, dict(lead))
            cur = self.get_lead(dup)
            upd: dict[str, Any] = {}
            tags = clean_tags([*clean_tags(cur["tags"]), *clean_tags(lead["tags"])])
            if ",".join(tags) != cur["tags"]:
                upd["tags"] = ",".join(tags)
            if (lead["notes"] or "").strip() and (lead["notes"] or "").strip() not in (cur["notes"] or ""):
                upd["notes"] = ((cur["notes"] + "\n") if cur["notes"] else "") + lead["notes"].strip()
            if upd:
                self.update_lead(dup, upd)
            self.skip_pending_for_lead(lead["id"], f"lead merged into project {target['name']}")
            c.execute("UPDATE activity SET lead_id = ? WHERE lead_id = ?", (dup, lead["id"]))
            c.execute("UPDATE outreach_queue SET lead_id = ? WHERE lead_id = ?", (dup, lead["id"]))
            c.execute("DELETE FROM leads WHERE id = ?", (lead["id"],))
            self.log_activity(dup, "merged", f"Merged duplicate moved from {src_name}")
        return "merged"

    def move_leads(self, ids: Sequence[int], project_id: int) -> dict[str, int]:
        """Move leads into `project_id`. A lead that already has an equivalent in the target is merged into it."""
        target = self._require_project(int(project_id))
        out = {"moved": 0, "merged": 0, "unchanged": 0, "missing": 0}
        with self.db.transaction():
            for raw in dict.fromkeys(int(i) for i in ids):
                lead = self.get_lead(raw)
                if lead is None:
                    out["missing"] += 1
                else:
                    out[self._move_one(lead, target)] += 1
        return out

    def copy_leads(self, ids: Sequence[int], project_id: int) -> dict[str, int]:
        """Copy leads into `project_id` (per-project dedupe). Keeps score/tags/notes; pipeline resets to 'New' and
        status to 'new' (an opted-out lead stays 'optout' so a copy can never be contacted)."""
        target = self._require_project(int(project_id))
        copied = dups = 0
        with self.db.transaction() as c:
            for raw in dict.fromkeys(int(i) for i in ids):
                lead = self.get_lead(raw)
                if lead is None:
                    continue
                d = dict(lead)
                if self.find_duplicate(d, target["id"]) is not None:
                    dups += 1
                    continue
                now = _now()
                row = {k: lead[k] for k in ("place_url", "name", "phone", "phone_norm", "email", "website",
                                            "instagram", "address", "city", "niche", "rating", "reviews", "score",
                                            "tags", "notes", "source", "consent")}
                row.update(pipeline="New", status="optout" if lead["status"] == "optout" else "new",
                           created_at=now, updated_at=now, last_contacted=None, project_id=target["id"])
                cols = list(row)
                cur = c.execute(f"INSERT INTO leads({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                [row[k] for k in cols])
                self.log_activity(int(cur.lastrowid), "copied", f"Copied from project id {lead['project_id']}")
                copied += 1
        return {"copied": copied, "duplicates": dups}

    def delete_project(self, project_id: int, move_to: int | None = None, delete_leads: bool = False) -> None:
        """Delete a project. If it has leads, either re-home them (`move_to`, duplicates are merged) or pass
        `delete_leads=True` to delete them too; otherwise ValueError. Its searches/campaigns follow the leads."""
        self._require_project(project_id)
        if move_to is not None and int(move_to) == int(project_id):
            raise ValueError("cannot move leads into the project being deleted")
        target = self._require_project(int(move_to)) if move_to is not None else None
        with self.db.transaction() as c:
            ids = [r["id"] for r in self._q("SELECT id FROM leads WHERE project_id = ?", (project_id,))]
            if ids and target is None and not delete_leads:
                raise ValueError(f"project has {len(ids)} leads: pass move_to=<project id> or delete_leads=True")
            if target is not None:
                for lid in ids:
                    lead = self.get_lead(lid)
                    if lead is not None:
                        self._move_one(lead, target)
                c.execute("UPDATE searches SET project_id = ? WHERE project_id = ?", (target["id"], project_id))
                c.execute("UPDATE campaigns SET project_id = ? WHERE project_id = ?", (target["id"], project_id))
            else:
                for lid in ids:
                    self.delete_lead(lid)
                c.execute("DELETE FROM searches WHERE project_id = ?", (project_id,))
                c.execute("UPDATE outreach_queue SET status = 'skipped', error = 'project deleted' "
                          "WHERE status = 'pending' AND campaign_id IN (SELECT id FROM campaigns WHERE project_id = ?)",
                          (project_id,))
                c.execute("DELETE FROM campaigns WHERE project_id = ?", (project_id,))
            c.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            if self.get_setting("active_project_id", "") == str(project_id):
                self.set_setting("active_project_id", "")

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

    def find_duplicate(self, d: dict[str, Any], project_id: int | None = None) -> int | None:
        """Existing lead matching `d` (phone_norm, then place_url, then name+city). With `project_id` only leads in
        that project count (dedupe is per project); None searches every project."""
        pc, pp = ("", []) if project_id is None else (" AND project_id = ?", [project_id])
        if d.get("phone_norm"):
            row = self._one("SELECT id FROM leads WHERE phone_norm = ?" + pc, [d["phone_norm"], *pp])
            if row:
                return row["id"]
        if d.get("place_url"):
            row = self._one("SELECT id FROM leads WHERE place_url = ?" + pc, [d["place_url"], *pp])
            if row:
                return row["id"]
        # name+city is only a fallback identity when the lead has no stronger key
        if not d.get("phone_norm") and not d.get("place_url") and d.get("name"):
            row = self._one(
                "SELECT id FROM leads WHERE LOWER(name) = LOWER(?) AND LOWER(city) = LOWER(?)" + pc + " LIMIT 1",
                [d["name"], d.get("city", ""), *pp],
            )
            if row:
                return row["id"]
        return None

    def place_url_exists(self, place_url: str, project_id: int | None = None) -> bool:
        if not place_url:
            return False
        if project_id is None:
            return self._one("SELECT 1 FROM leads WHERE place_url = ?", (place_url,)) is not None
        return self._one("SELECT 1 FROM leads WHERE place_url = ? AND project_id = ?",
                         (place_url, project_id)) is not None

    def resolve_project_id(self, project_id: int | None = None) -> int:
        """Explicit id if given, else the active project, else (creating it if needed) the default project."""
        if project_id is not None:
            return int(project_id)
        active = self.get_active_project_id()
        return active if active is not None else self.ensure_default_project()

    def upsert_lead(self, data: dict[str, Any], project_id: int | None = None) -> tuple[int, bool]:
        d = self._prepare(data)
        with self.db.transaction() as c:
            pid = self.resolve_project_id(project_id)
            existing = self.find_duplicate(d, pid)
            if existing is not None:
                self._fill_blanks(existing, d)
                return existing, False
            now = _now()
            d.setdefault("created_at", now)
            d["updated_at"] = now
            d["project_id"] = pid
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
        if f.get("project_id") not in (None, ""):
            try:
                pid = int(f["project_id"])
            except (TypeError, ValueError):
                clauses.append("0")  # a non-numeric project matches nothing (and never reaches the SQL text)
            else:
                clauses.append("leads.project_id = ?")
                p.append(pid)
        text = (f.get("text") or "").strip()
        if text:
            like = _like(text)
            clauses.append(
                "(leads.name LIKE ? ESCAPE '\\' OR leads.phone LIKE ? ESCAPE '\\' "
                "OR leads.phone_norm LIKE ? ESCAPE '\\' OR leads.city LIKE ? ESCAPE '\\' "
                "OR leads.niche LIKE ? ESCAPE '\\' OR leads.tags LIKE ? ESCAPE '\\')"
            )
            p += [like] * 6
        for col in ("city", "niche", "score", "pipeline", "status"):
            v = f.get(col)
            if v not in (None, ""):
                if isinstance(v, (list, tuple, set)):
                    vals = list(v)
                    clauses.append(f"leads.{col} IN ({', '.join('?' * len(vals))})" if vals else "0")
                    p += vals
                else:
                    clauses.append(f"leads.{col} = ?")
                    p.append(v)
        if f.get("has_website") is not None:
            clauses.append("TRIM(leads.website) != ''" if f["has_website"] else "TRIM(leads.website) = ''")
        if f.get("has_phone") is not None:
            clauses.append("leads.phone_norm != ''" if f["has_phone"] else "leads.phone_norm = ''")
        if f.get("has_email") is not None:
            clauses.append("TRIM(leads.email) != ''" if f["has_email"] else "TRIM(leads.email) = ''")
        if f.get("min_rating") is not None:
            clauses.append("leads.rating >= ?")
            p.append(float(f["min_rating"]))
        if f.get("max_rating") is not None:
            clauses.append("leads.rating <= ?")
            p.append(float(f["max_rating"]))
        if f.get("tag"):
            clauses.append("(',' || LOWER(leads.tags) || ',') LIKE ? ESCAPE '\\'")
            p.append("%," + _esc(str(f["tag"]).strip().lower()) + ",%")
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", p

    def query_leads(
        self, filters: dict[str, Any] | None = None, sort: str = "created_at", direction: str = "desc",
        limit: int = 100, offset: int = 0,
    ) -> list[sqlite3.Row]:
        where, p = self._where(filters)
        col = SORT_SQL.get(sort, "leads.created_at")
        dirn = "ASC" if str(direction).lower() == "asc" else "DESC"
        # NULL ratings sort last regardless of direction
        sql = (f"SELECT leads.*, p.name AS project_name, p.color AS project_color {_LEAD_FROM}{where} "
               f"ORDER BY ({col} IS NULL), {col} {dirn}, leads.id {dirn} LIMIT ? OFFSET ?")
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

    def distinct_values(self, column: str, project_id: int | None = None) -> list[str]:
        if column not in DISTINCT_COLUMNS:
            raise ValueError(f"column not allowed: {column}")
        pc, pp = ("", []) if project_id is None else (" AND project_id = ?", [project_id])
        rows = self._q(f"SELECT DISTINCT {column} AS v FROM leads WHERE {column} != ''{pc} ORDER BY {column}", pp)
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
                       campaign_id: int | None = None, override_history: bool = False) -> int:
        now = _now()
        with self.db.transaction() as c:
            return int(c.execute(
                "INSERT INTO outreach_queue(lead_id, channel, template_id, body, subject, scheduled_at, status, "
                "campaign_id, override_history, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)",
                (lead_id, channel, template_id, body or "", subject or "", scheduled_at, campaign_id,
                 1 if override_history else 0, now, now),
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

    def next_due_queue_item(self, channel: str, now: str, campaign_id: int | None = None) -> sqlite3.Row | None:
        """Oldest pending item that is due (scheduled_at NULL = as soon as possible)."""
        cc, cp = ("", []) if campaign_id is None else (" AND campaign_id = ?", [int(campaign_id)])
        return self._one(
            "SELECT * FROM outreach_queue WHERE channel = ? AND status = 'pending' "
            f"AND (scheduled_at IS NULL OR scheduled_at <= ?){cc} "
            "ORDER BY (scheduled_at IS NOT NULL), scheduled_at, id LIMIT 1", (channel, now, *cp))

    def next_scheduled_at(self, channel: str, campaign_id: int | None = None) -> str | None:
        cc, cp = ("", []) if campaign_id is None else (" AND campaign_id = ?", [int(campaign_id)])
        row = self._one("SELECT MIN(scheduled_at) AS s FROM outreach_queue WHERE channel = ? AND status = 'pending'"
                        + cc, (channel, *cp))
        return row["s"] if row else None

    def claim_queue_item(self, item_id: int, attempt_id: str = "", account_id: str | int = "",
                         at: str | None = None) -> bool:
        """Durable send marker: atomically move pending -> sending (with an attempt id and the account that will
        send it) BEFORE the send call. False if someone else changed the item first."""
        with self.db.transaction() as c:
            return c.execute(
                "UPDATE outreach_queue SET status = 'sending', attempts = attempts + 1, attempt_id = ?, "
                "account_id = ?, updated_at = ? WHERE id = ? AND status = 'pending'",
                (attempt_id or "", str(account_id or ""), at or _now(), item_id)).rowcount == 1

    def set_queue_status(self, item_id: int, status: str, error: str = "", sent_at: str | None = None,
                         error_code: str | None = None, at: str | None = None) -> None:
        with self.db.transaction() as c:
            c.execute("UPDATE outreach_queue SET status = ?, error = ?, sent_at = COALESCE(?, sent_at), "
                      "error_code = COALESCE(?, error_code), updated_at = ? WHERE id = ?",
                      (status, error or "", sent_at, error_code, at or _now(), item_id))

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

    # A message that may have gone out (sent, or 'needs_review' = interrupted / unconfirmed) uses up the daily cap.
    _USED = "(status = 'sent' OR status = 'needs_review')"
    _USED_TS = "COALESCE(sent_at, updated_at)"

    def count_sent_between(self, channel: str, start: str, end: str, account_id: str | int | None = None) -> int:
        ac, ap = ("", []) if account_id is None else (" AND account_id = ?", [str(account_id)])
        return self._one(
            f"SELECT COUNT(*) AS n FROM outreach_queue WHERE channel = ? AND {self._USED} "
            f"AND {self._USED_TS} >= ? AND {self._USED_TS} < ?{ac}", (channel, start, end, *ap))["n"]

    def sent_hours(self, channel: str, before: str, account_id: str | int | None = None) -> list[str]:
        """Distinct 'YYYY-MM-DD HH' (UTC) buckets with a sent item before `before` - for warm-up day counting."""
        ac, ap = ("", []) if account_id is None else (" AND account_id = ?", [str(account_id)])
        return [r["h"] for r in self._q(
            f"SELECT DISTINCT substr({self._USED_TS}, 1, 13) AS h FROM outreach_queue WHERE channel = ? "
            f"AND {self._USED} AND {self._USED_TS} IS NOT NULL AND {self._USED_TS} < ?{ac} ORDER BY h",
            (channel, before, *ap))]

    def last_sent_at(self, channel: str) -> str | None:
        row = self._one(f"SELECT MAX({self._USED_TS}) AS s FROM outreach_queue WHERE channel = ? AND {self._USED}",
                        (channel,))
        return row["s"] if row else None

    def interrupted_to_review(self, channel: str | None, message: str) -> list[int]:
        """Crash recovery. Items left in 'sending' MAY have been delivered, so they are never retried: they become
        'needs_review' (and a needs_review contact-history row is written so nobody messages that person again
        until the user decides). Returns the queue ids."""
        now = _now()
        cl, p = ("", []) if channel is None else (" AND q.channel = ?", [channel])
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT q.id, q.lead_id, q.channel, q.account_id, q.campaign_id, q.updated_at, l.phone_norm, l.email, "
                "l.project_id FROM outreach_queue q LEFT JOIN leads l ON l.id = q.lead_id "
                f"WHERE q.status = 'sending'{cl}", p).fetchall()
            for r in rows:
                # updated_at stays the moment the send started: that is when the message may have gone out
                c.execute("UPDATE outreach_queue SET status = 'needs_review', error = ?, error_code = 'interrupted' "
                          "WHERE id = ?", (message, r["id"]))
                target = (r["phone_norm"] if r["channel"] == "whatsapp" else (r["email"] or "").strip().lower()) or ""
                if target:
                    c.execute("INSERT OR IGNORE INTO contact_history(lead_id, channel, target, account_id, ts, result, "
                              "queue_id, campaign_id, project_id, error) VALUES (?, ?, ?, ?, ?, 'needs_review', ?, ?, ?, ?)",
                              (r["lead_id"], r["channel"], target, r["account_id"] or "", r["updated_at"] or now,
                               r["id"], r["campaign_id"], r["project_id"], message))
                if r["lead_id"] is not None:
                    c.execute("INSERT INTO activity(lead_id, ts, kind, detail) VALUES (?, ?, 'needs_review', ?)",
                              (r["lead_id"], now, f"{r['channel']}: interrupted while sending (queue #{r['id']}); "
                                                  "check the chat / sent folder before retrying"))
        return [int(r["id"]) for r in rows]

    # ---- contact history (who was contacted, on which channel/account, when, with what result) ----
    CONTACT_RESULTS = ("sent", "failed", "needs_review")

    @staticmethod
    def contact_target(channel: str, phone_norm: str | None, email: str | None) -> str:
        return (phone_norm or "") if channel == "whatsapp" else (email or "").strip().lower()

    def add_contact(self, lead_id: int | None, channel: str, target: str, account_id: str | int, ts: str, result: str,
                    queue_id: int | None = None, campaign_id: int | None = None, project_id: int | None = None,
                    error: str = "") -> int | None:
        """Record one real send attempt (idempotent per queue item). No-op for an empty target."""
        if not target:
            return None
        if result not in self.CONTACT_RESULTS:
            raise ValueError(f"invalid contact result: {result}")
        with self.db.transaction() as c:
            if queue_id is not None:
                c.execute("DELETE FROM contact_history WHERE queue_id = ?", (queue_id,))
            cur = c.execute(
                "INSERT INTO contact_history(lead_id, channel, target, account_id, ts, result, queue_id, campaign_id, "
                "project_id, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (lead_id, channel, target, str(account_id or ""), ts, result, queue_id, campaign_id, project_id,
                 error or ""))
            return int(cur.lastrowid)

    def contact_rows(self, phone_norm: str | None = None, email: str | None = None, channel: str | None = None,
                     since: str | None = None, results: Sequence[str] | None = ("sent", "needs_review")
                     ) -> list[sqlite3.Row]:
        """History rows for a person (phone and/or email; any project, any account), newest first."""
        tg = [t for t in ((phone_norm or "").strip(), (email or "").strip().lower()) if t]
        if not tg:
            return []
        cl, p = [f"target IN ({', '.join('?' * len(tg))})"], list(tg)
        if channel:
            cl.append("channel = ?")
            p.append(channel)
        if since:
            cl.append("ts >= ?")
            p.append(since)
        if results:
            cl.append(f"result IN ({', '.join('?' * len(results))})")
            p += list(results)
        return self._q("SELECT * FROM contact_history WHERE " + " AND ".join(cl) + " ORDER BY ts DESC, id DESC", p)

    def contacted_since(self, channel: str, target: str, since: str) -> bool:
        """Was this exact phone/email messaged on this channel since `since` (sent or possibly sent)?"""
        return bool(target) and self._one(
            "SELECT 1 FROM contact_history WHERE channel = ? AND target = ? AND ts >= ? "
            "AND result IN ('sent','needs_review') LIMIT 1", (channel, target, since)) is not None

    def resolve_contact(self, queue_id: int, result: str) -> None:
        if result not in self.CONTACT_RESULTS:
            raise ValueError(f"invalid contact result: {result}")
        with self.db.transaction() as c:
            c.execute("UPDATE contact_history SET result = ? WHERE queue_id = ?", (result, queue_id))

    def contact_history_days(self) -> int:
        try:
            return max(0, int(float(self.get_setting("outreach.history_days", "30") or 30)))
        except (TypeError, ValueError):
            return 30

    def set_wa_verified(self, verdicts: dict[str, bool | None], project_id: int | None = None) -> int:
        """Store the result of a 'is this number on WhatsApp?' check ({phone_norm: True/False/None}). None = unknown
        (check failed) and is not stored. Returns rows updated (a number can exist in several projects)."""
        n = 0
        now = _now()
        pc, pp = ("", []) if project_id is None else (" AND project_id = ?", [int(project_id)])
        with self.db.transaction() as c:
            for phone, ok in verdicts.items():
                if ok is None or not phone:
                    continue
                n += c.execute(f"UPDATE leads SET wa_verified = ?, wa_verified_at = ? WHERE phone_norm = ?{pc}",
                               (1 if ok else 0, now, phone, *pp)).rowcount
        return n

    # ---- schedules ----
    SCHEDULE_FIELDS = ("name", "enabled", "kind", "time_hhmm", "weekdays", "run_at", "cron_expr", "channel", "accounts",
                       "rotate", "project_id", "campaign_id", "template_id", "source_mode", "source_filters", "count",
                       "max_per_run", "delay_min", "delay_max", "quiet_start", "quiet_end", "respect_quiet",
                       "missed_policy", "grace_minutes", "last_slot", "last_run_at")

    def add_schedule(self, **fields: Any) -> int:
        bad = set(fields) - set(self.SCHEDULE_FIELDS)
        if bad:
            raise ValueError(f"unknown schedule field(s): {sorted(bad)}")
        fields.setdefault("name", "Schedule")
        cols = list(fields) + ["created_at"]
        with self.db.transaction() as c:
            return int(c.execute(
                f"INSERT INTO schedules({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [*fields.values(), _now()]).lastrowid)

    def update_schedule(self, schedule_id: int, **fields: Any) -> None:
        bad = set(fields) - set(self.SCHEDULE_FIELDS)
        if bad:
            raise ValueError(f"unknown schedule field(s): {sorted(bad)}")
        if not fields:
            return
        with self.db.transaction() as c:
            c.execute(f"UPDATE schedules SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                      [*fields.values(), int(schedule_id)])

    def get_schedule(self, schedule_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM schedules WHERE id = ?", (int(schedule_id),))

    def list_schedules(self, channel: str | None = None) -> list[sqlite3.Row]:
        if channel:
            return self._q("SELECT * FROM schedules WHERE channel = ? ORDER BY id", (channel,))
        return self._q("SELECT * FROM schedules ORDER BY id")

    def delete_schedule(self, schedule_id: int) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM schedules WHERE id = ?", (int(schedule_id),))

    def add_schedule_run(self, schedule_id: int, planned_at: str, trigger: str = "schedule", status: str = "running",
                         reason: str = "", started_at: str | None = None) -> int:
        with self.db.transaction() as c:
            return int(c.execute(
                "INSERT INTO schedule_runs(schedule_id, planned_at, started_at, trigger, status, reason) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (int(schedule_id), planned_at, started_at if started_at is not None else _now(), trigger, status,
                 reason)).lastrowid)

    def update_schedule_run(self, run_id: int, **fields: Any) -> None:
        ok = {"finished_at", "status", "sent", "failed", "skipped", "reason"}
        bad = set(fields) - ok
        if bad:
            raise ValueError(f"unknown schedule run field(s): {sorted(bad)}")
        if fields:
            with self.db.transaction() as c:
                c.execute(f"UPDATE schedule_runs SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                          [*fields.values(), int(run_id)])

    def list_schedule_runs(self, schedule_id: int | None = None, limit: int = 50) -> list[sqlite3.Row]:
        if schedule_id is None:
            return self._q("SELECT r.*, s.name AS schedule_name FROM schedule_runs r "
                           "LEFT JOIN schedules s ON s.id = r.schedule_id ORDER BY r.id DESC LIMIT ?", (int(limit),))
        return self._q("SELECT r.*, s.name AS schedule_name FROM schedule_runs r "
                       "LEFT JOIN schedules s ON s.id = r.schedule_id WHERE r.schedule_id = ? "
                       "ORDER BY r.id DESC LIMIT ?", (int(schedule_id), int(limit)))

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
    def start_search(self, niche: str, city: str, project_id: int | None = None) -> int:
        with self.db.transaction() as c:
            return int(c.execute(
                "INSERT INTO searches(niche, city, started_at, status, project_id) VALUES (?, ?, ?, 'running', ?)",
                (niche, city, _now(), project_id),
            ).lastrowid)

    def finish_search(self, search_id: int, found: int, new_count: int, status: str = "done") -> None:
        with self.db.transaction() as c:
            c.execute(
                "UPDATE searches SET finished_at = ?, found = ?, new_count = ?, status = ? WHERE id = ?",
                (_now(), found, new_count, status, search_id),
            )

    def list_searches(self, limit: int = 50, project_id: int | None = None) -> list[sqlite3.Row]:
        if project_id is None:
            return self._q("SELECT * FROM searches ORDER BY id DESC LIMIT ?", (int(limit),))
        return self._q("SELECT * FROM searches WHERE project_id = ? ORDER BY id DESC LIMIT ?",
                       (int(project_id), int(limit)))

    # ---- campaigns ----
    def create_campaign(self, name: str, channel: str, template_id: int | None = None,
                        project_id: int | None = None, status: str = "draft") -> int:
        ents.require_feature("campaigns")
        with self.db.transaction() as c:
            return int(c.execute(
                "INSERT INTO campaigns(name, channel, template_id, created_at, status, project_id) "
                "VALUES (?, ?, ?, ?, ?, ?)", (name, channel, template_id, _now(), status, project_id),
            ).lastrowid)

    def get_campaign(self, campaign_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM campaigns WHERE id = ?", (campaign_id,))

    def list_campaigns(self, project_id: int | None = None) -> list[sqlite3.Row]:
        if project_id is None:
            return self._q("SELECT * FROM campaigns ORDER BY id DESC")
        return self._q("SELECT * FROM campaigns WHERE project_id = ? ORDER BY id DESC", (int(project_id),))

    def set_campaign_project(self, campaign_id: int, project_id: int, only_if_unset: bool = True) -> None:
        with self.db.transaction() as c:
            c.execute("UPDATE campaigns SET project_id = ? WHERE id = ?" + (" AND project_id IS NULL"
                                                                            if only_if_unset else ""),
                      (project_id, campaign_id))

    # ---- stats / backup ----
    def stats(self, project_id: int | None = None) -> dict[str, Any]:
        w, p = ("", []) if project_id is None else (" WHERE project_id = ?", [int(project_id)])
        wc = w  # for queries that already have a WHERE we use `and_`
        and_ = ("", []) if project_id is None else (" AND project_id = ?", [int(project_id)])
        total = self._one(f"SELECT COUNT(*) AS n FROM leads{w}", p)["n"]
        new_7d = self._one(f"SELECT COUNT(*) AS n FROM leads WHERE created_at >= datetime('now', '-7 days'){and_[0]}",
                           and_[1])["n"]
        return {
            "total": total,
            "new_7d": new_7d,
            "by_score": {r["score"]: r["n"] for r in
                         self._q(f"SELECT score, COUNT(*) AS n FROM leads{wc} GROUP BY score", p)},
            "by_pipeline": {r["pipeline"]: r["n"] for r in
                            self._q(f"SELECT pipeline, COUNT(*) AS n FROM leads{wc} GROUP BY pipeline", p)},
            "top_cities": [(r["city"], r["n"]) for r in self._q(
                f"SELECT city, COUNT(*) AS n FROM leads WHERE city != ''{and_[0]} GROUP BY city "
                "ORDER BY n DESC, city LIMIT 10", and_[1])],
            "per_day": [(r["d"], r["n"]) for r in self._q(
                "SELECT substr(created_at, 1, 10) AS d, COUNT(*) AS n FROM leads "
                f"WHERE created_at >= datetime('now', '-30 days'){and_[0]} GROUP BY d ORDER BY d", and_[1])],
        }

    def project_stats(self, project_id: int) -> dict[str, Any]:
        """stats() for one project plus its searches/campaigns counts and last activity."""
        st = self.stats(project_id)
        st["searches"] = self._one("SELECT COUNT(*) AS n FROM searches WHERE project_id = ?", (project_id,))["n"]
        st["campaigns"] = self._one("SELECT COUNT(*) AS n FROM campaigns WHERE project_id = ?", (project_id,))["n"]
        st["high"] = st["by_score"].get("High", 0)
        st["last_activity"] = self._one(
            "SELECT MAX(updated_at) AS t FROM leads WHERE project_id = ?", (project_id,))["t"]
        return st

    def backup_db(self) -> Path:
        dest = paths.backups_dir() / f"leadgen-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.db"
        out = sqlite3.connect(dest)
        try:
            self.db.conn().backup(out)
        finally:
            out.close()
        return dest

    # ---- WhatsApp accounts (multi-account; auth folders live under paths.wa_accounts_dir()) ----
    _WA_FIELDS = ("label", "phone", "jid", "status", "daily_cap", "last_connected")
    ACTIVE_WA_KEY = "wa.active_account"

    def add_wa_account(self, label: str = "", phone: str = "") -> int:
        label = (label or "").strip()
        with self.db.transaction() as c:
            lim = ents.current().limit("whatsapp_accounts")
            if lim is not None and c.execute("SELECT COUNT(*) AS n FROM whatsapp_accounts").fetchone()["n"] >= lim:
                raise ents.PlanLimitError(ents.account_limit_message("WhatsApp", lim), "plan_limit:whatsapp_accounts")
            if not label:
                n = c.execute("SELECT COUNT(*) AS n FROM whatsapp_accounts").fetchone()["n"]
                label = f"Account {n + 1}"
            cur = c.execute(
                "INSERT INTO whatsapp_accounts(label, phone, status, created_at) VALUES (?, ?, 'logged_out', ?)",
                (label, phone or "", _now()),
            )
            return int(cur.lastrowid)

    def list_wa_accounts(self) -> list[sqlite3.Row]:
        return self._q("SELECT * FROM whatsapp_accounts ORDER BY id")

    def get_wa_account(self, account_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM whatsapp_accounts WHERE id = ?", (int(account_id),))

    def rename_wa_account(self, account_id: int, label: str) -> None:
        label = (label or "").strip()
        if not label:
            raise ValueError("Give the account a name.")
        self.update_wa_account(account_id, label=label)

    def update_wa_account(self, account_id: int, **fields: Any) -> None:
        bad = set(fields) - set(self._WA_FIELDS)
        if bad:
            raise ValueError(f"unknown whatsapp account field(s): {sorted(bad)}")
        if not fields:
            return
        if "daily_cap" in fields and fields["daily_cap"] is not None:
            fields["daily_cap"] = max(1, int(fields["daily_cap"]))
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.db.transaction() as c:
            c.execute(f"UPDATE whatsapp_accounts SET {sets} WHERE id = ?", (*fields.values(), int(account_id)))

    def set_wa_status(self, account_id: int, status: str, phone: str | None = None, jid: str | None = None) -> None:
        """Record a connection status; stamps last_connected when it becomes 'connected'."""
        f: dict[str, Any] = {"status": status}
        if phone:
            f["phone"] = phone
        if jid:
            f["jid"] = jid
        if status == "connected":
            f["last_connected"] = _now()
        self.update_wa_account(account_id, **f)

    def remove_wa_account(self, account_id: int) -> None:
        """Delete the registry row only; the caller removes the auth folder (see services.wa_baileys)."""
        with self.db.transaction() as c:
            c.execute("DELETE FROM whatsapp_accounts WHERE id = ?", (int(account_id),))
        if self.get_setting(self.ACTIVE_WA_KEY) == str(int(account_id)):
            self.set_setting(self.ACTIVE_WA_KEY, "")

    def get_active_wa_account_id(self) -> int | None:
        """The account used for manual/test sends: the chosen one if it still exists, else the first."""
        raw = self.get_setting(self.ACTIVE_WA_KEY, "") or ""
        if raw.isdigit() and self.get_wa_account(int(raw)) is not None:
            return int(raw)
        row = self._one("SELECT id FROM whatsapp_accounts ORDER BY id LIMIT 1")
        return None if row is None else int(row["id"])

    def set_active_wa_account(self, account_id: int) -> None:
        if self.get_wa_account(account_id) is None:
            raise ValueError("No such WhatsApp account.")
        self.set_setting(self.ACTIVE_WA_KEY, int(account_id))
