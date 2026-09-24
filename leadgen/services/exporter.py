import csv
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..db.repo import Repo

EXPORT_COLUMNS = (
    "name", "phone", "phone_norm", "email", "website", "instagram", "address", "city", "niche", "rating", "reviews",
    "score", "pipeline", "status", "tags", "notes", "source", "consent", "place_url", "created_at", "last_contacted",
)


def _rows(rows: Iterable[Mapping[str, Any]] | None, repo: Repo | None, filters: dict[str, Any] | None):
    if rows is not None:
        return rows
    if repo is None:
        raise ValueError("either rows or repo is required")
    return repo.iter_leads(filters)


def export_csv(path: str | Path, rows: Iterable[Mapping[str, Any]] | None = None, repo: Repo | None = None,
               filters: dict[str, Any] | None = None) -> int:
    n = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(EXPORT_COLUMNS)
        for r in _rows(rows, repo, filters):
            w.writerow(["" if r[c] is None else r[c] for c in EXPORT_COLUMNS])
            n += 1
    return n


def export_xlsx(path: str | Path, rows: Iterable[Mapping[str, Any]] | None = None, repo: Repo | None = None,
                filters: dict[str, Any] | None = None) -> int:
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Leads")
    ws.append(list(EXPORT_COLUMNS))
    n = 0
    for r in _rows(rows, repo, filters):
        ws.append([r[c] for c in EXPORT_COLUMNS])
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
        "suppressed": repo.is_suppressed(lead["phone_norm"] or None, lead["email"] or None),
    }
    Path(path).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return True
