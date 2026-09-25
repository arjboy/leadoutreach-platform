import csv
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Iterator

from .. import entitlements as ents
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

# Resource limits for untrusted files (a hostile or accidentally huge CSV/XLSX must not hang or exhaust the app).
MAX_CSV_BYTES = 50 * 1024 * 1024
MAX_XLSX_BYTES = 30 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED = 300 * 1024 * 1024     # sum of all parts once inflated (zip-bomb guard)
MAX_XLSX_PARTS = 2000
MAX_ROWS = 200_000
MAX_CELL_CHARS = 2000
_CTRL = re.compile("[" + "".join(chr(c) for c in (*range(0, 9), 11, 12, *range(14, 32), 127)) + "]")


class ImportLimitError(ValueError):
    """The file is too large / too complex to import safely. The message is user-readable."""


def _clean(v: Any) -> Any:
    """Strings: drop control characters and cap the length. Other types pass through."""
    if isinstance(v, str):
        return _CTRL.sub("", v)[:MAX_CELL_CHARS]
    return v


def _check_size(path: Path, limit: int, what: str) -> None:
    size = path.stat().st_size
    if size > limit:
        raise ImportLimitError(f"That {what} file is too large ({size // (1024 * 1024)} MB; the limit is "
                               f"{limit // (1024 * 1024)} MB). Split it into smaller files.")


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
            out[field] = _clean(val)
    return out


def _import_rows(rows: Iterable[dict[str, Any]], repo: Repo, default_cc: str, source: str,
                 project_id: int | None = None) -> dict[str, int]:
    counts = {"added": 0, "duplicate": 0, "invalid": 0}
    with repo.db.transaction():
        for n_rows, raw in enumerate(rows, 1):
            if n_rows > MAX_ROWS:
                raise ImportLimitError(f"That file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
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
    _check_size(path, MAX_CSV_BYTES, "CSV")
    with open(path, newline="", encoding="utf-8-sig") as fh:
        try:
            yield from csv.DictReader(fh)
        except csv.Error as e:
            raise ImportLimitError(f"That CSV file could not be read safely ({e}).") from e


def import_csv(path: str | Path, repo: Repo, default_cc: str = "91", project_id: int | None = None) -> dict[str, int]:
    ents.require_feature("import")
    return _import_rows(_read_csv(Path(path)), repo, default_cc, "csv", project_id)


def import_xlsx(path: str | Path, repo: Repo, default_cc: str = "91", project_id: int | None = None) -> dict[str, int]:
    ents.require_feature("import")
    import zipfile

    from openpyxl import load_workbook

    p = Path(path)
    _check_size(p, MAX_XLSX_BYTES, "Excel")
    try:
        with zipfile.ZipFile(p) as z:
            infos = z.infolist()
            if len(infos) > MAX_XLSX_PARTS or sum(i.file_size for i in infos) > MAX_XLSX_UNCOMPRESSED:
                raise ImportLimitError("That Excel file expands to an unsafe size and was not opened.")
    except zipfile.BadZipFile as e:
        raise ImportLimitError("That is not a valid .xlsx file.") from e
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
