import csv
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Iterator

from ..db.repo import PIPELINES, STATUSES, Repo
from .phone import normalize_phone

ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("name", "business", "business name", "title", "company"),
    "phone": ("phone", "mobile", "contact", "phone number", "telephone", "mobile number"),
    "email": ("email", "e-mail", "email address"),
    "website": ("website", "url", "site", "web"),
    "address": ("address", "location"),
    "city": ("city", "town"),
    "rating": ("rating", "stars"),
    "reviews": ("reviews", "review count", "reviews count", "ratings count"),
    "niche": ("niche", "category", "industry", "type"),
    "tags": ("tags", "tag", "labels"),
}
_LOOKUP = {alias: field for field, names in ALIASES.items() for alias in names}


def _to_float(v: Any) -> float | None:
    if v is None or str(v).strip() == "":
        return None
    try:
        return float(str(v).strip().replace(",", "."))
    except ValueError:
        return None


def _to_int(v: Any) -> int | None:
    if v is None or str(v).strip() == "":
        return None
    digits = re.sub(r"[^\d]", "", str(v))
    return int(digits) if digits else None


def _map_row(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in raw.items():
        field = _LOOKUP.get(str(key or "").strip().lower())
        if field and field not in out and val not in (None, ""):
            out[field] = val
    return out


def _import_rows(rows: Iterable[dict[str, Any]], repo: Repo, default_cc: str, source: str,
                 project_id: int | None = None) -> dict[str, int]:
    counts = {"added": 0, "duplicate": 0, "invalid": 0}
    with repo.db.transaction():
        for raw in rows:
            m = _map_row(raw)
            name = str(m.get("name", "")).strip()
            phone_raw = str(m.get("phone", "")).strip()
            phone_norm = normalize_phone(phone_raw, default_cc) if phone_raw else ""
            if not name or (phone_raw and not phone_norm):
                counts["invalid"] += 1
                continue
            lead = {
                **{k: v for k, v in m.items() if k not in ("rating", "reviews")},
                "phone_norm": phone_norm,
                "rating": _to_float(m.get("rating")),
                "reviews": _to_int(m.get("reviews")),
                "source": source,
                "consent": f"{source}_import",
            }
            _, created = repo.upsert_lead(lead, project_id)
            counts["added" if created else "duplicate"] += 1
    return counts


def _read_csv(path: Path) -> Iterator[dict[str, Any]]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        yield from csv.DictReader(fh)


def import_csv(path: str | Path, repo: Repo, default_cc: str = "91", project_id: int | None = None) -> dict[str, int]:
    return _import_rows(_read_csv(Path(path)), repo, default_cc, "csv", project_id)


def import_xlsx(path: str | Path, repo: Repo, default_cc: str = "91", project_id: int | None = None) -> dict[str, int]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        it = wb.active.iter_rows(values_only=True)
        header = next(it, None)
        if header is None:
            return {"added": 0, "duplicate": 0, "invalid": 0}
        keys = [str(h) if h is not None else "" for h in header]
        rows = (dict(zip(keys, r)) for r in it if any(v not in (None, "") for v in r))
        return _import_rows(rows, repo, default_cc, "xlsx", project_id)
    finally:
        wb.close()


def _legacy_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}


LEGACY_PROJECT_NAME = "Legacy import"


def import_legacy_db(legacy_path: str | Path, repo: Repo, default_cc: str = "91",
                     project_id: int | None = None) -> dict[str, int]:
    uri = Path(legacy_path).resolve().as_uri() + "?mode=ro"
    legacy = sqlite3.connect(uri, uri=True)
    legacy.row_factory = sqlite3.Row
    counts = {"added": 0, "duplicate": 0, "invalid": 0, "optouts": 0}
    try:
        tables = {r[0] for r in legacy.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        with repo.db.transaction():
            if project_id is None:  # no target given: use (or create) the dedicated "Legacy import" project
                row = repo._one("SELECT id FROM projects WHERE name = ? COLLATE NOCASE", (LEGACY_PROJECT_NAME,))
                project_id = row["id"] if row else repo.create_project(
                    LEGACY_PROJECT_NAME, description="Imported from the legacy lead-gen database.")
            if "leads" in tables:
                for row in legacy.execute("SELECT * FROM leads"):
                    r = dict(row)
                    phone_norm = normalize_phone(r.get("phone"), default_cc)
                    name = (r.get("name") or "").strip()
                    if not phone_norm or not name:
                        counts["invalid"] += 1
                        continue
                    lead: dict[str, Any] = {
                        "name": name,
                        "phone": r.get("phone") or "",
                        "phone_norm": phone_norm,
                        "city": r.get("city") or "",
                        "source": r.get("source") or "",
                        "rating": _to_float(r.get("rating")),
                        "website": r.get("website") or "",
                        "instagram": r.get("instagram") or "",
                        "email": r.get("email") or "",
                        "tags": r.get("tags") or "",
                        "notes": r.get("notes") or "",
                        "status": r["status"] if r.get("status") in STATUSES else "new",
                        "pipeline": r["pipeline"] if r.get("pipeline") in PIPELINES else "New",
                        "consent": "legacy_import",
                        "last_contacted": r.get("last_sent"),
                    }
                    if r.get("first_seen"):
                        lead["created_at"] = r["first_seen"]
                    _, created = repo.upsert_lead(lead, project_id)
                    counts["added" if created else "duplicate"] += 1
            if "optouts" in tables:
                cols = _legacy_columns(legacy, "optouts")
                for row in legacy.execute("SELECT * FROM optouts"):
                    r = dict(row)
                    if repo.add_suppression(
                        phone=r.get("phone"), reason=r.get("reason") or "legacy optout",
                        added_at=r.get("optout_at") if "optout_at" in cols else None,
                    ):
                        counts["optouts"] += 1
    finally:
        legacy.close()
    return counts
