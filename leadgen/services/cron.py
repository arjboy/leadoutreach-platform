"""Standard 5-field cron expressions (minute hour day-of-month month day-of-week), local time, no dependencies.

Supports ``*``, lists (``1,15``), ranges (``9-17``), steps (``*/15``, ``10-50/10``, ``5/20``), month names (JAN..DEC),
weekday names (SUN..SAT, where 0 and 7 are both Sunday) and the macros @hourly @daily @midnight @weekly @monthly
@yearly/@annually. When BOTH day-of-month and day-of-week are restricted the day matches if EITHER matches (Vixie
cron behaviour). All times are naive LOCAL datetimes (the scheduler converts to/from timestamps).

``validate()`` returns a friendly error string (or None); ``next_runs()`` gives the preview shown in the UI.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

MACROS = {
    "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *", "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *", "@midnight": "0 0 * * *", "@hourly": "0 * * * *",
}
_MONTHS = {n: i + 1 for i, n in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                            "nov", "dec"))}
_DOWS = {n: i for i, n in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))}
_FIELDS = (("minute", 0, 59, None), ("hour", 0, 23, None), ("day of month", 1, 31, None),
           ("month", 1, 12, _MONTHS), ("day of week", 0, 7, _DOWS))
MAX_YEARS = 8


class CronError(ValueError):
    """str(e) is always safe to show to the user."""


@dataclass(frozen=True)
class CronSpec:
    minutes: frozenset[int]
    hours: frozenset[int]
    doms: frozenset[int]
    months: frozenset[int]
    dows: frozenset[int]          # 0 = Sunday .. 6 = Saturday
    dom_star: bool
    dow_star: bool
    expr: str

    def day_matches(self, d: date) -> bool:
        dow = (d.weekday() + 1) % 7
        dom_ok, dow_ok = d.day in self.doms, dow in self.dows
        if self.dom_star and self.dow_star:
            return True
        if self.dom_star:
            return dow_ok
        if self.dow_star:
            return dom_ok
        return dom_ok or dow_ok

    def matches(self, dt: datetime) -> bool:
        return (dt.minute in self.minutes and dt.hour in self.hours and dt.month in self.months
                and self.day_matches(dt.date()))


def _value(tok: str, name: str, lo: int, hi: int, names: dict[str, int] | None) -> int:
    t = tok.strip().lower()
    if not t:
        raise CronError(f"Empty value in the {name} field.")
    if names and t in names:
        v = names[t]
    elif t.isdigit():
        v = int(t)
    else:
        raise CronError(f"'{tok}' is not a valid {name} value.")
    if not lo <= v <= hi:
        raise CronError(f"{v} is out of range for {name} ({lo}-{hi}).")
    return v


def _parse_field(text: str, name: str, lo: int, hi: int, names: dict[str, int] | None) -> tuple[frozenset[int], bool]:
    if not text.strip():
        raise CronError(f"The {name} field is empty.")
    out: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise CronError(f"Empty item in the {name} field ('{text}').")
        rng, _, step_s = part.partition("/")
        step = 1
        if "/" in part:
            if not step_s.isdigit() or int(step_s) < 1:
                raise CronError(f"The step in '{part}' ({name}) must be a whole number of 1 or more.")
            step = int(step_s)
        if rng == "*":
            a, b = lo, hi
        elif "-" in rng:
            x, _, y = rng.partition("-")
            a, b = _value(x, name, lo, hi, names), _value(y, name, lo, hi, names)
            if a > b:
                raise CronError(f"The range '{rng}' in {name} goes backwards.")
        else:
            a = _value(rng, name, lo, hi, names)
            b = hi if "/" in part else a
        out.update(range(a, b + 1, step))
    return frozenset(out), text.strip().startswith("*")


def parse(expr: str) -> CronSpec:
    raw = (expr or "").strip()
    if not raw:
        raise CronError("Enter a cron expression such as '0 10 * * 1-5' (10:00 on weekdays).")
    text = MACROS.get(raw.lower(), raw)
    parts = text.split()
    if len(parts) != 5:
        raise CronError(f"A cron expression has 5 fields (minute hour day-of-month month day-of-week), "
                        f"but this has {len(parts)}.")
    sets: list[frozenset[int]] = []
    stars: list[bool] = []
    for tok, (name, lo, hi, names) in zip(parts, _FIELDS):
        s, star = _parse_field(tok, name, lo, hi, names)
        sets.append(s)
        stars.append(star)
    dows = frozenset(0 if d == 7 else d for d in sets[4])
    spec = CronSpec(sets[0], sets[1], sets[2], sets[3], dows, stars[2], stars[4], " ".join(parts))
    if not spec.dom_star and spec.dow_star and not any(_month_has_day(m, d) for m in spec.months for d in spec.doms):
        raise CronError("This expression never runs: none of the chosen months has that day of the month.")
    return spec


def _month_has_day(month: int, day: int) -> bool:
    return day <= (29 if month == 2 else 30 if month in (4, 6, 9, 11) else 31)


def validate(expr: str) -> str | None:
    try:
        parse(expr)
        return None
    except CronError as e:
        return str(e)


def next_after(spec: CronSpec, after: datetime) -> datetime | None:
    """First matching minute STRICTLY after ``after`` (naive local time), or None."""
    t = after.replace(second=0, microsecond=0, tzinfo=None) + timedelta(minutes=1)
    limit = t + timedelta(days=366 * MAX_YEARS)
    minutes = sorted(spec.minutes)
    while t <= limit:
        if t.month not in spec.months:
            t = datetime(t.year + (t.month == 12), t.month % 12 + 1, 1)
            continue
        if not spec.day_matches(t.date()):
            t = datetime(t.year, t.month, t.day) + timedelta(days=1)
            continue
        if t.hour not in spec.hours:
            t = t.replace(minute=0) + timedelta(hours=1)
            continue
        if t.minute not in spec.minutes:
            nxt = next((m for m in minutes if m > t.minute), None)
            t = t.replace(minute=nxt) if nxt is not None else t.replace(minute=0) + timedelta(hours=1)
            continue
        return t
    return None


def next_runs(expr: str | CronSpec, after: datetime, n: int = 5) -> list[datetime]:
    spec = expr if isinstance(expr, CronSpec) else parse(expr)
    out: list[datetime] = []
    t = after
    while len(out) < n:
        t = next_after(spec, t)
        if t is None:
            break
        out.append(t)
    return out


def between(spec: CronSpec, start: datetime, end: datetime, limit: int = 2000) -> list[datetime]:
    """Occurrences with start < t <= end (naive local)."""
    out: list[datetime] = []
    t = start
    while len(out) < limit:
        t = next_after(spec, t)
        if t is None or t > end:
            break
        out.append(t)
    return out


def describe(expr: str) -> str:
    """Short human hint for the common shapes; falls back to the expression itself."""
    try:
        s = parse(expr)
    except CronError:
        return expr
    if len(s.minutes) == 1 and len(s.hours) == 1 and s.dom_star and s.dow_star and len(s.months) == 12:
        return f"every day at {min(s.hours):02d}:{min(s.minutes):02d}"
    if len(s.minutes) == 1 and len(s.hours) == 1 and s.dom_star and len(s.months) == 12 and not s.dow_star:
        names = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
        days = ", ".join(names[d] for d in sorted(s.dows, key=lambda d: (d + 6) % 7))
        return f"{days} at {min(s.hours):02d}:{min(s.minutes):02d}"
    return s.expr
