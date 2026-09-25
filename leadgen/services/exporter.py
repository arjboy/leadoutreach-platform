import csv
import json
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

from .. import entitlements as ents
from ..db.repo import Repo

EXPORT_COLUMNS = (
    "name", "project", "phone", "phone_norm", "email", "website", "instagram", "address", "city", "niche", "rating", "reviews",
    "score", "pipeline", "status", "tags", "notes", "source", "consent", "place_url", "created_at", "last_contacted",
)


def _rows(rows: Iterable[Mapping[str, Any]] | None, repo: Repo | None, filters: dict[str, Any] | None,
          project_id: int | None = None):
    if rows is not None:
        return rows
    if repo is None:
        raise ValueError("either rows or repo is required")
    if project_id is not None:
        filters = {**(filters or {}), "project_id": project_id}
    return repo.iter_leads(filters)


_FORMULA_LEAD = ("=", "+", "-", "@", chr(9), chr(13), chr(10))
_NUMBER_LIKE = re.compile(r"^[+-]?[\d\s().-]+$")      # "+91 98200 07919", "-12.5": inert even if a spreadsheet parses them


def safe_cell(v: Any) -> Any:
    """Neutralise spreadsheet formula injection (CSV injection): a text cell that starts with = + - @ TAB CR LF (after
    any leading whitespace) gets a leading apostrophe so Excel/Sheets/LibreOffice show it as text and never run it.
    Pure phone-number/number-looking values and non-strings are left alone."""
    if not isinstance(v, str) or not v:
        return v
    head = v.lstrip(" ")
    if head and head[0] in _FORMULA_LEAD and not _NUMBER_LIKE.match(head):
        return "'" + v
    return v


def _cell(r: Mapping[str, Any], col: str) -> Any:
    """Row value for an export column; 'project' comes from the joined project_name (blank if the row lacks it)."""
    if col == "project":
        try:
            return safe_cell(r["project_name"] or "")
        except (KeyError, IndexError):
            return ""
    return "" if r[col] is None else safe_cell(r[col])


def export_csv(path: str | Path, rows: Iterable[Mapping[str, Any]] | None = None, repo: Repo | None = None,
               filters: dict[str, Any] | None = None, project_id: int | None = None) -> int:
    ents.require_feature("export")
    n = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(EXPORT_COLUMNS)
        for r in _rows(rows, repo, filters, project_id):
            w.writerow([_cell(r, c) for c in EXPORT_COLUMNS])
            n += 1
    return n


def export_xlsx(path: str | Path, rows: Iterable[Mapping[str, Any]] | None = None, repo: Repo | None = None,
                filters: dict[str, Any] | None = None, project_id: int | None = None) -> int:
    from openpyxl import Workbook

    ents.require_feature("export")
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Leads")
    ws.append(list(EXPORT_COLUMNS))
    n = 0
    for r in _rows(rows, repo, filters, project_id):
        ws.append([_cell(r, c) for c in EXPORT_COLUMNS])
        n += 1
    wb.save(path)
    return n


def export_lead_data(repo: Repo, lead_id: int, path: str | Path) -> bool:
    lead = repo.get_lead(lead_id)
    if lead is None:
        return False
    payload = {
        "lead": dict(lead),
        "activity": [dict(a) for a in repo.get_activity(lead_id)],
        # a data-subject export must cover everything held about the person, not only the lead card
        "messages_queued_or_sent": [dict(r) for r in repo._q("SELECT * FROM outreach_queue WHERE lead_id = ?", (lead_id,))],
        "contact_history": [dict(r) for r in repo._q("SELECT * FROM contact_history WHERE lead_id = ?", (lead_id,))],
        "suppressed": repo.is_suppressed(lead["phone_norm"] or None, lead["email"] or None),
    }
    Path(path).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return True
