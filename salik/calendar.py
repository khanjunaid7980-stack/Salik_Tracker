"""Ramadan, public-holiday and school-break lookup.

Data lives in ``ref/ramadan.csv``, ``ref/holidays.csv`` and ``ref/school_breaks.csv`` and is
maintained by a human. Nothing in this module invents dates. NOTE: this module is named
``calendar``; always run code via ``python -m salik.<module>`` from the repo
root, never from inside ``salik/``, or the stdlib ``calendar`` is shadowed.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from salik.config import REF_DIR


def _truthy(value: str) -> bool:
    return str(value).strip().lower() in {"true", "1", "yes"}


@dataclass(frozen=True)
class CalendarEntry:
    """One Ramadan period, holiday or school break, with its verification flag."""

    start: date
    end: date
    name: str
    verified: bool


@dataclass
class Calendar:
    """Lookup of Ramadan periods and holidays.

    Calendar data is injected so tests can use synthetic dates.
    """

    ramadan: list[CalendarEntry] = field(default_factory=list)
    holidays: list[CalendarEntry] = field(default_factory=list)
    school_breaks: list[CalendarEntry] = field(default_factory=list)

    def is_ramadan(self, day: date) -> bool:
        """True if ``day`` lies inside any Ramadan period (inclusive)."""
        return any(e.start <= day <= e.end for e in self.ramadan)

    def is_holiday(self, day: date) -> bool:
        """True if ``day`` is a listed public holiday or designated event."""
        return any(e.start <= day <= e.end for e in self.holidays)

    def is_school_break(self, day: date) -> bool:
        """True if schools are out (or remote) on ``day``."""
        return any(e.start <= day <= e.end for e in self.school_breaks)

    def is_normal_week(self, day: date) -> bool:
        """True if no Monday-to-Friday day of ``day``'s week is a holiday, Ramadan or school break."""
        monday = day - timedelta(days=day.weekday())
        return not any(self.is_holiday(d) or self.is_ramadan(d) or self.is_school_break(d)
                       for d in (monday + timedelta(days=i) for i in range(5)))

    def unverified_count(self) -> int:
        """Number of calendar rows still flagged ``verified: false``."""
        return sum(1 for e in (*self.ramadan, *self.holidays, *self.school_breaks) if not e.verified)


def make_calendar(
    ramadan: list[tuple[date, date]] | None = None,
    holidays: list[date] | None = None,
    school_breaks: list[tuple[date, date]] | None = None,
) -> Calendar:
    """Build a calendar from plain tuples (used by tests)."""
    return Calendar(
        ramadan=[CalendarEntry(s, e, "ramadan", True) for s, e in (ramadan or [])],
        holidays=[CalendarEntry(d, d, "holiday", True) for d in (holidays or [])],
        school_breaks=[CalendarEntry(s, e, "school break", True) for s, e in (school_breaks or [])],
    )


def load_calendar(ref_dir: Path | None = None) -> Calendar:
    """Load ``ramadan.csv``, ``holidays.csv`` and ``school_breaks.csv`` from ``ref_dir``."""
    ref = Path(ref_dir) if ref_dir else REF_DIR
    ramadan: list[CalendarEntry] = []
    with (ref / "ramadan.csv").open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            ramadan.append(
                CalendarEntry(
                    date.fromisoformat(row["start_date"]),
                    date.fromisoformat(row["end_date"]),
                    f"ramadan {row['year']}",
                    _truthy(row["verified"]),
                )
            )
    holidays: list[CalendarEntry] = []
    with (ref / "holidays.csv").open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            d = date.fromisoformat(row["date"])
            holidays.append(CalendarEntry(d, d, row["name"], _truthy(row["verified"])))
    breaks: list[CalendarEntry] = []
    with (ref / "school_breaks.csv").open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            breaks.append(
                CalendarEntry(
                    date.fromisoformat(row["start_date"]),
                    date.fromisoformat(row["end_date"]),
                    row["name"],
                    _truthy(row["verified"]),
                )
            )
    return Calendar(ramadan=ramadan, holidays=holidays, school_breaks=breaks)
