"""Collector v2: 15-minute slots, raw API fields only, append-only daily CSVs.

* Slots are 15-minute boundaries in Dubai time. Tariff, window and day type are
  taken from the SLOT time, never from the moment the request returned.
* ``salik.schedule`` decides which points are due in a slot.
* One row per (slot, point) holding the final outcome. ``attempts`` records how
  many API calls it took. The monthly quota counts calls (sum of attempts), not rows.
* Raw files: ``data/raw/YYYY/MM/YYYY-MM-DD.csv`` (Dubai date), deduplicated on
  ``slot_utc`` + ``point_id``. The old 8 points go to ``data/old8/`` in the same layout.
* This module never touches ``data/traffic_log.csv`` (legacy, read-only history).

Run from the repo root: ``python -m salik.collector --loop --max-minutes 345``.
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

import requests

from salik import schedule, tomtom, verdict
from salik.calendar import Calendar, load_calendar
from salik.config import (
    CALLS_CSV, DUBAI_TZ, MONTHLY_HARD_CAP, MONTHLY_SOFT_CAP, OLD_RAW_DIR, RAW_DIR,
    RAW_SCHEMA_VERSION, REPO_ROOT, SLOT_MINUTES, UTC,
)
from salik.gates import Point, load_old_points, load_points
from salik.tariffs import day_type, tariff_aed, to_dubai, window

log = logging.getLogger("salik.collector")

RAW_COLUMNS = [
    "schema_version", "slot_utc", "slot_dubai", "polled_at_utc", "point_id",
    "gate_id", "pair_id",
    "current_speed_kmph", "freeflow_speed_kmph", "current_tt_s", "freeflow_tt_s",
    "confidence", "road_closure", "frc",
    "seg_start_lat", "seg_start_lon", "seg_end_lat", "seg_end_lon",
    "seg_bearing_deg", "zoom", "http_status", "error", "attempts",
    "day_type", "tariff_aed", "window",
]
MEASUREMENT_FIELDS = [
    "current_speed_kmph", "freeflow_speed_kmph", "current_tt_s", "freeflow_tt_s",
    "confidence", "road_closure", "frc", "seg_start_lat", "seg_start_lon",
    "seg_end_lat", "seg_end_lon", "seg_bearing_deg",
]

MAX_RETRIES = 2
BACKOFF_BASE_S = 2.0
#: A fresh job starting this soon after a slot boundary polls that slot at once. Long enough to
#: cover the hand-over from one queued run to the next.
IMMEDIATE_GRACE_S = 420
#: Repo paths the collector commits.
DATA_PATHS = ("data/raw", "data/old8", "data/calls.csv")
ERROR_MAX_CHARS = 300

Fetch = Callable[[float, float, int], dict]


# ---------------------------------------------------------------------------
# Time and paths
# ---------------------------------------------------------------------------

def utcnow() -> datetime:
    """Current time as an aware UTC datetime."""
    return datetime.now(UTC)


def slot_floor(ts: datetime) -> datetime:
    """Floor ``ts`` to its 15-minute boundary, in Dubai time. Naive input is Dubai time."""
    t = to_dubai(ts)
    return t.replace(minute=t.minute // SLOT_MINUTES * SLOT_MINUTES, second=0, microsecond=0)


def iso_utc(ts: datetime) -> str:
    return ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_dubai(ts: datetime) -> str:
    return ts.astimezone(DUBAI_TZ).isoformat(timespec="seconds")


def raw_path(raw_dir: Path, slot: datetime) -> Path:
    """Daily partition file for the Dubai date of ``slot``."""
    d = to_dubai(slot).date()
    return Path(raw_dir) / f"{d.year:04d}" / f"{d.month:02d}" / f"{d.isoformat()}.csv"


# ---------------------------------------------------------------------------
# Raw layer I/O
# ---------------------------------------------------------------------------

def read_day(path: Path) -> list[dict]:
    """All rows of a daily file (empty list if it does not exist yet)."""
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def calls_used(rows: list[dict]) -> int:
    """API calls spent according to ``rows``: the sum of ``attempts`` (a missing value counts as 1)."""
    total = 0
    for r in rows:
        try:
            total += int(r.get("attempts") or 1)
        except ValueError:
            total += 1
    return total


def month_calls(when: datetime, dirs: list[Path]) -> int:
    """API calls recorded in ``when``'s Dubai calendar month across the raw directories."""
    d = to_dubai(when).date()
    return sum(calls_used(read_day(f))
               for root in dirs
               for f in (Path(root) / f"{d.year:04d}" / f"{d.month:02d}").glob("*.csv"))


def may_start_run(when: datetime, dirs: list[Path], soft_cap: int = MONTHLY_SOFT_CAP) -> bool:
    """False once the month has reached the soft cap: a run in progress finishes, no new one starts."""
    return month_calls(when, dirs) < soft_cap


def append_row(path: Path, row: dict) -> None:
    """Append one row, writing the header if the file is new."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=RAW_COLUMNS, lineterminator="\n")
        if new:
            w.writeheader()
        w.writerow(row)


# ---------------------------------------------------------------------------
# Polling
# ---------------------------------------------------------------------------

def _retryable(exc: tomtom.TomTomError) -> bool:
    """Transient failures only: network errors, 429 and 5xx. Other 4xx will not fix themselves."""
    s = exc.http_status
    return s is None or s == 429 or s >= 500


def _clean_error(msg: str, key: str | None) -> str:
    return " ".join(tomtom.redact(msg, key).split())[:ERROR_MAX_CHARS]


def _blank_row(point: Point, slot: datetime, cal: Calendar) -> dict:
    row = {c: "" for c in RAW_COLUMNS}
    row.update(
        schema_version=RAW_SCHEMA_VERSION,
        slot_utc=iso_utc(slot),
        slot_dubai=iso_dubai(slot),
        point_id=point.point_id,
        gate_id=point.gate_id,
        pair_id=point.pair_id or "",
        zoom=point.zoom,
        day_type=day_type(slot, cal),
        tariff_aed=tariff_aed(slot, cal),
        window=window(slot, cal),
    )
    return row


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def poll_point(
    point: Point, slot: datetime, cal: Calendar, fetch: Fetch, *,
    calls_left: int, max_retries: int = MAX_RETRIES,
    sleep: Callable[[float], None] = time.sleep, now: Callable[[], datetime] = utcnow,
) -> tuple[dict | None, int]:
    """Poll one point with retries. Returns ``(row, calls_made)``.

    ``row`` is ``None`` when ``calls_left`` is 0 (quota), otherwise a row holding
    the final outcome. ``MissingKeyError`` is not caught: it is fatal.
    """
    row = _blank_row(point, slot, cal)
    key = os.environ.get(tomtom.KEY_ENV)
    calls = 0
    last_exc: tomtom.TomTomError | None = None
    for attempt in range(max_retries + 1):
        if calls >= calls_left:
            break
        calls += 1
        try:
            data = fetch(point.lat, point.lon, point.zoom)
        except tomtom.MissingKeyError:
            raise
        except tomtom.TomTomError as exc:
            last_exc = exc
            if attempt < max_retries and _retryable(exc):
                sleep(BACKOFF_BASE_S * 2 ** attempt)
                continue
            break
        row["polled_at_utc"] = iso_utc(now())
        for f in MEASUREMENT_FIELDS:
            row[f] = _fmt(data.get(f))
        row["zoom"] = data.get("zoom", point.zoom)
        row["http_status"] = _fmt(data.get("http_status"))
        row["attempts"] = calls
        return row, calls
    if calls == 0:
        return None, 0
    row["polled_at_utc"] = iso_utc(now())
    row["http_status"] = _fmt(last_exc.http_status) if last_exc else ""
    row["error"] = _clean_error(str(last_exc), key) if last_exc else "quota exhausted mid-retry"
    row["attempts"] = calls
    return row, calls


@dataclass
class SlotResult:
    """Outcome of one slot."""

    slot: datetime
    skipped: str | None = None  # "not_due" | "complete" | "quota"
    polled: int = 0
    errors: int = 0
    calls: int = 0
    notes: list[str] = field(default_factory=list)


def collect_slot(
    slot: datetime, points: list[Point], cal: Calendar, *, raw_dir: Path, fetch: Fetch,
    calls_left: int = MONTHLY_HARD_CAP, max_retries: int = MAX_RETRIES,
    sleep: Callable[[float], None] = time.sleep, now: Callable[[], datetime] = utcnow,
) -> SlotResult:
    """Collect ``points`` (those due now) for ``slot``, never making more than ``calls_left`` calls."""
    res = SlotResult(slot=slot)
    if not points:
        res.skipped = "not_due"
        return res
    path = raw_path(raw_dir, slot)
    existing = read_day(path)
    done = {(r["slot_utc"], r["point_id"]) for r in existing}
    slot_key = iso_utc(slot)
    todo = [p for p in points if (slot_key, p.point_id) not in done]
    if not todo:
        res.skipped = "complete"
        return res
    # Points in one poll_group share a TomTom segment: poll the first, copy to the rest.
    groups: dict[str, list[Point]] = {}
    for p in todo:
        groups.setdefault(p.poll_group or p.point_id, []).append(p)
    if len(groups) > calls_left:
        res.skipped = "quota"
        log.warning("quota guard: %d calls needed, %d left this month; slot %s skipped",
                    len(groups), max(calls_left, 0), iso_dubai(slot))
        return res
    for members in groups.values():
        p = members[0]
        row, calls = poll_point(p, slot, cal, fetch, calls_left=calls_left - res.calls,
                                max_retries=max_retries, sleep=sleep, now=now)
        if row is None:
            res.skipped = "quota"
            res.notes.append(f"quota reached before {p.point_id}")
            log.warning("quota guard: monthly cap reached mid-slot at %s", p.point_id)
            break
        res.calls += calls
        append_row(path, row)
        res.polled += 1
        if row["error"]:
            res.errors += 1
        for q in members[1:]:  # copies cost no API call, so attempts is 0
            crow = _blank_row(q, slot, cal)
            for k in ("polled_at_utc", "http_status", "error", *MEASUREMENT_FIELDS):
                crow[k] = row[k]
            crow["zoom"] = row["zoom"]
            crow["attempts"] = 0
            append_row(path, crow)
            res.polled += 1
            if crow["error"]:
                res.errors += 1
    return res


def run_slot(
    slot: datetime, points: list[Point], cal: Calendar, *, raw_dir: Path, fetch: Fetch,
    old_points: list[Point] = (), old_dir: Path | None = None, hard_cap: int = MONTHLY_HARD_CAP,
    **kwargs,
) -> list[SlotResult]:
    """Both series for one slot, sharing the monthly cap."""
    dirs = [raw_dir] + ([old_dir] if old_dir else [])
    used = month_calls(slot, dirs)
    results = [collect_slot(slot, schedule.due_points(slot, points, cal), cal, raw_dir=raw_dir,
                            fetch=fetch, calls_left=hard_cap - used, **kwargs)]
    if old_points and old_dir and schedule.old_points_due(slot, cal):
        results.append(collect_slot(slot, list(old_points), cal, raw_dir=old_dir, fetch=fetch,
                                    calls_left=hard_cap - used - results[0].calls, **kwargs))
    return results


# ---------------------------------------------------------------------------
# Git sync
# ---------------------------------------------------------------------------

class GitSyncError(RuntimeError):
    """Raised when data could not be pushed after all retries."""


GIT_IDENTITY = ["-c", "user.name=github-actions[bot]",
                "-c", "user.email=github-actions[bot]@users.noreply.github.com"]


def git_sync(
    repo_dir: Path = REPO_ROOT, *, run: Callable = subprocess.run, retries: int = 3,
    sleep: Callable[[float], None] = time.sleep, paths: tuple[str, ...] = DATA_PATHS,
) -> None:
    """Commit ``paths`` and push them, retrying ``retries`` times.

    Each attempt is ``git pull --rebase`` then ``git push``. Raises ``GitSyncError``
    if the push never succeeds: the caller must treat that as a failed run.
    """
    def git(*args: str) -> subprocess.CompletedProcess:
        return run(["git", *GIT_IDENTITY, *args], cwd=repo_dir, capture_output=True, text=True)

    # "git add" fails on a path that does not exist yet (old8 before its first evening).
    paths = tuple(p for p in paths if (Path(repo_dir) / p).exists()) or paths
    if git("add", "--", *paths).returncode != 0:
        raise GitSyncError("git add failed")
    if git("diff", "--cached", "--quiet", "--", *paths).returncode != 0:
        msg = f"chore: raw traffic data {datetime.now(UTC).strftime('%Y-%m-%dT%H:%MZ')}"
        c = git("commit", "-m", msg)
        if c.returncode != 0:
            raise GitSyncError(f"git commit failed: {c.stderr.strip()[:200]}")
    b = git("rev-parse", "--abbrev-ref", "HEAD")
    branch = (b.stdout or "").strip()
    if b.returncode != 0 or not branch or branch == "HEAD":
        raise GitSyncError("cannot sync from a detached HEAD")
    last = ""
    for i in range(1, retries + 1):
        pull = git("pull", "--rebase", "origin", branch)
        if pull.returncode != 0:
            git("rebase", "--abort")
            last = f"pull --rebase failed: {(pull.stderr or '').strip()[:200]}"
        else:
            push = git("push", "origin", f"HEAD:{branch}")
            if push.returncode == 0:
                log.info("git sync ok (attempt %d)", i)
                return
            last = f"push failed: {(push.stderr or '').strip()[:200]}"
        log.warning("git sync attempt %d/%d failed: %s", i, retries, last)
        if i < retries:
            sleep(2 ** i)
    raise GitSyncError(f"push failed after {retries} attempts: {last}")


# ---------------------------------------------------------------------------
# Loop mode
# ---------------------------------------------------------------------------

def run_loop(
    points: list[Point], cal: Calendar, *, raw_dir: Path, fetch: Fetch, max_minutes: float,
    git_sync_minutes: float | None, repo_dir: Path = REPO_ROOT,
    clock: Callable[[], datetime] = utcnow, sleep: Callable[[float], None] = time.sleep,
    sync: Callable[..., None] | None = None, hard_cap: int = MONTHLY_HARD_CAP,
    old_points: list[Point] = (), old_dir: Path | None = None,
    before_sync: Callable[[], None] | None = None,
) -> int:
    """Poll every slot until ``max_minutes`` have passed. Returns a process exit code.

    * 0: finished (and, if syncing, the final push succeeded).
    * 1: the final git push failed after retries. Data is NOT safely stored.
    * 2: fatal configuration error (missing API key).
    """
    sync = sync or git_sync  # resolved at call time so it can be patched

    def save_and_sync() -> None:
        if before_sync:
            try:
                before_sync()
            except Exception:  # the saved call must never stop raw data reaching the repo
                log.exception("could not save the quarter's call")
        sync(repo_dir)
    start = clock()
    deadline = start + timedelta(minutes=max_minutes)
    next_sync = start + timedelta(minutes=git_sync_minutes) if git_sync_minutes else None
    first = slot_floor(start)
    target = first if (start - first).total_seconds() <= IMMEDIATE_GRACE_S \
        else first + timedelta(minutes=SLOT_MINUTES)
    code = 0
    try:
        while target <= deadline:
            wait = (target - clock()).total_seconds()
            if wait > 0:
                sleep(wait + 1)  # land just after the boundary
            slot = slot_floor(clock())
            try:
                results = run_slot(slot, points, cal, raw_dir=raw_dir, fetch=fetch,
                                   old_points=old_points, old_dir=old_dir, hard_cap=hard_cap,
                                   sleep=sleep, now=clock)
            except tomtom.MissingKeyError as exc:
                log.error("fatal: %s", exc)
                code = 2
                break
            for r in results:
                if r.skipped != "not_due":
                    log.info("slot %s: %s polled=%d errors=%d calls=%d", iso_dubai(slot),
                             r.skipped or "ok", r.polled, r.errors, r.calls)
            if next_sync and clock() >= next_sync:
                try:
                    save_and_sync()
                except GitSyncError as exc:
                    log.error("periodic git sync failed (will retry later): %s", exc)
                next_sync = clock() + timedelta(minutes=git_sync_minutes)
            target = slot + timedelta(minutes=SLOT_MINUTES)
    except KeyboardInterrupt:
        log.warning("interrupted; running final git sync")
    if git_sync_minutes:
        try:
            save_and_sync()
        except GitSyncError as exc:
            log.error("FINAL git sync failed, data not pushed: %s", exc)
            return 1
    return code


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _make_fetch() -> Fetch:
    session = requests.Session()
    return lambda lat, lon, zoom: tomtom.fetch_point(lat, lon, zoom, session=session)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Salik TomTom collector v2")
    ap.add_argument("--loop", action="store_true", help="poll every slot until --max-minutes")
    ap.add_argument("--max-minutes", type=float, default=345)
    ap.add_argument("--git-sync-minutes", type=float, default=0,
                    help="commit and push the data this often, and at exit (0 = never)")
    ap.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    ap.add_argument("--old-dir", type=Path, default=OLD_RAW_DIR)
    ap.add_argument("--check-cap", action="store_true",
                    help="only say whether a new run may start (sets the workflow output 'open')")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

    dirs = [args.raw_dir, args.old_dir]
    used, open_ = month_calls(utcnow(), dirs), may_start_run(utcnow(), dirs)
    log.info("TomTom calls this month: %d (no new run at %d, never above %d)",
             used, MONTHLY_SOFT_CAP, MONTHLY_HARD_CAP)
    if args.check_cap:
        out = os.environ.get("GITHUB_OUTPUT")
        if out:
            with open(out, "a", encoding="utf-8") as fh:
                fh.write(f"open={'true' if open_ else 'false'}\n")
        return 0
    if not os.environ.get(tomtom.KEY_ENV):
        log.error("%s is not set", tomtom.KEY_ENV)
        return 2
    if not open_:
        log.warning("monthly soft cap reached: not starting a run until the month resets")
        return 0
    points, old_points = load_points(), load_old_points()
    cal = load_calendar()
    fetch = _make_fetch()
    if args.loop:
        def _term(signum, frame):  # let the loop run its final git sync
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, _term)
        return run_loop(points, cal, raw_dir=args.raw_dir, fetch=fetch,
                        max_minutes=args.max_minutes,
                        git_sync_minutes=args.git_sync_minutes or None,
                        old_points=old_points, old_dir=args.old_dir,
                        before_sync=lambda: verdict.save(CALLS_CSV))
    try:
        results = run_slot(slot_floor(utcnow()), points, cal, raw_dir=args.raw_dir, fetch=fetch,
                           old_points=old_points, old_dir=args.old_dir)
    except tomtom.MissingKeyError as exc:
        log.error("fatal: %s", exc)
        return 2
    for r in results:
        log.info("slot %s: %s polled=%d errors=%d calls=%d", iso_dubai(r.slot),
                 r.skipped or "ok", r.polled, r.errors, r.calls)
    return 0


if __name__ == "__main__":
    sys.exit(main())
