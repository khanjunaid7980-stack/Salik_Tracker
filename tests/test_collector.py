from datetime import datetime, timedelta, timezone

import pytest

from salik import collector, tomtom
from salik.collector import (
    RAW_COLUMNS, calls_used, collect_slot, may_start_run, month_calls, raw_path, read_day, run_loop,
    run_slot, slot_floor,
)
from salik.config import DUBAI_TZ, MONTHLY_HARD_CAP, MONTHLY_SOFT_CAP
from tests.conftest import dubai
from tests.helpers import FakeClock, FakeFetch, make_points

SECRET = "TOPSECRETKEY999"
NOSLEEP = lambda s: None


def err(status, msg="boom"):
    def script(n, *a):
        raise tomtom.TomTomError(msg, status)
    return script


# ---- slot math -------------------------------------------------------------
def test_slot_floor_boundaries():
    assert slot_floor(dubai(2026, 12, 7, 14, 59)) == dubai(2026, 12, 7, 14, 45)
    assert slot_floor(datetime(2026, 12, 7, 15, 0, 0, tzinfo=DUBAI_TZ)) == dubai(2026, 12, 7, 15, 0)
    assert slot_floor(datetime(2026, 12, 7, 10, 7, 30, tzinfo=timezone.utc)) == dubai(2026, 12, 7, 14, 0)
    assert slot_floor(datetime(2026, 12, 7, 14, 14, 59, 999999)) == dubai(2026, 12, 7, 14, 0)  # naive = Dubai


def test_raw_columns_include_attempts_and_no_revenue():
    assert "attempts" in RAW_COLUMNS
    assert not [c for c in RAW_COLUMNS if "rev" in c or "aed_hr" in c]
    assert RAW_COLUMNS[:3] == ["schema_version", "slot_utc", "slot_dubai"]


def test_partition_uses_dubai_date(tmp_path):
    # 00:15 Dubai is 20:15 UTC on the previous day
    assert raw_path(tmp_path, dubai(2026, 12, 7, 0, 15)) == tmp_path / "2026" / "12" / "2026-12-07.csv"


# ---- rows ------------------------------------------------------------------
def test_row_content_uses_slot_not_poll_time(tmp_path, cal):
    slot = dubai(2026, 12, 7, 9, 45)  # peak slot, even if the response lands after 10:00
    late = lambda: datetime(2026, 12, 7, 6, 0, 20, tzinfo=timezone.utc)  # 10:00:20 Dubai
    collect_slot(slot, make_points(1), cal, raw_dir=tmp_path, fetch=FakeFetch(), now=late)
    (row,) = read_day(raw_path(tmp_path, slot))
    assert row["tariff_aed"] == "6" and row["window"] == "peak" and row["day_type"] == "mon_sat"
    assert row["slot_utc"] == "2026-12-07T05:45:00Z" and row["slot_dubai"] == "2026-12-07T09:45:00+04:00"
    assert row["polled_at_utc"] == "2026-12-07T06:00:20Z"
    assert row["schema_version"] == "1" and row["attempts"] == "1" and row["http_status"] == "200"
    assert row["current_speed_kmph"] == "62" and row["road_closure"] == "false" and row["frc"] == "FRC0"
    assert row["error"] == "" and list(row) == RAW_COLUMNS


def test_deduplicates_on_slot_and_point(tmp_path, cal):
    slot, pts, f = dubai(2026, 12, 7, 12, 0), make_points(3), FakeFetch()
    assert collect_slot(slot, pts, cal, raw_dir=tmp_path, fetch=f).polled == 3
    second = collect_slot(slot, pts, cal, raw_dir=tmp_path, fetch=f)
    assert second.skipped == "complete" and f.calls == 3
    assert len(read_day(raw_path(tmp_path, slot))) == 3


def test_partial_slot_only_polls_missing_points(tmp_path, cal):
    slot, pts, f = dubai(2026, 12, 7, 12, 0), make_points(3), FakeFetch()
    collect_slot(slot, pts[:1], cal, raw_dir=tmp_path, fetch=f)
    assert collect_slot(slot, pts, cal, raw_dir=tmp_path, fetch=f).polled == 2 and f.calls == 3


# ---- errors and retries ----------------------------------------------------
def test_server_error_retries_twice_and_writes_error_row(tmp_path, cal):
    sleeps, f = [], FakeFetch(err(500, "server exploded"))
    slot = dubai(2026, 12, 7, 12, 0)
    r = collect_slot(slot, make_points(1), cal, raw_dir=tmp_path, fetch=f, sleep=sleeps.append)
    (row,) = read_day(raw_path(tmp_path, slot))
    assert f.calls == 3 and sleeps == [2.0, 4.0] and r.errors == 1 and r.calls == 3
    assert row["http_status"] == "500" and "server exploded" in row["error"] and row["attempts"] == "3"
    assert row["current_speed_kmph"] == "" and row["freeflow_speed_kmph"] == ""
    assert row["tariff_aed"] == "4"  # still stamped from the slot


def test_client_error_not_retried(tmp_path, cal):
    f = FakeFetch(err(403, "forbidden"))
    collect_slot(dubai(2026, 12, 7, 12, 0), make_points(1), cal, raw_dir=tmp_path, fetch=f, sleep=NOSLEEP)
    assert f.calls == 1


def test_network_error_retried_then_success(tmp_path, cal):
    def script(n, lat, lon, zoom):
        if n == 1:
            raise tomtom.TomTomError("ConnectionError: reset")
        return FakeFetch()(lat, lon, zoom)
    slot = dubai(2026, 12, 7, 12, 0)
    r = collect_slot(slot, make_points(1), cal, raw_dir=tmp_path, fetch=FakeFetch(script), sleep=NOSLEEP)
    (row,) = read_day(raw_path(tmp_path, slot))
    assert row["attempts"] == "2" and row["error"] == "" and r.errors == 0 and row["current_speed_kmph"] == "62"


def test_error_text_redacts_key(tmp_path, cal, monkeypatch):
    monkeypatch.setenv("TOMTOM_API_KEY", SECRET)
    f = FakeFetch(err(403, f"denied https://x/?point=1,2&key={SECRET} and raw {SECRET}"))
    slot = dubai(2026, 12, 7, 12, 0)
    collect_slot(slot, make_points(1), cal, raw_dir=tmp_path, fetch=f, sleep=NOSLEEP)
    text = raw_path(tmp_path, slot).read_text()
    assert SECRET not in text and "REDACTED" in text


def test_missing_key_is_fatal_not_an_error_row(tmp_path, cal):
    def script(*a):
        raise tomtom.MissingKeyError("TOMTOM_API_KEY is not set")
    with pytest.raises(tomtom.MissingKeyError):
        collect_slot(dubai(2026, 12, 7, 12, 0), make_points(1), cal, raw_dir=tmp_path, fetch=FakeFetch(script))


# ---- quota: monthly, counts calls, never rows -----------------------------
def seed_day(tmp_path, slot, n_rows, attempts):
    path = raw_path(tmp_path, slot)
    for i in range(n_rows):
        row = {c: "" for c in RAW_COLUMNS}
        row.update(slot_utc=f"seed{i}", point_id=f"S{i}", attempts=attempts)
        collector.append_row(path, row)


def test_cap_constants():
    assert (MONTHLY_SOFT_CAP, MONTHLY_HARD_CAP) == (19_000, 20_000)


def test_month_count_sums_attempts_across_days_and_series(tmp_path):
    raw, old = tmp_path / "raw", tmp_path / "old8"
    seed_day(raw, dubai(2026, 12, 1, 12, 0), n_rows=5, attempts=3)
    seed_day(raw, dubai(2026, 12, 7, 12, 0), n_rows=2, attempts=1)
    seed_day(old, dubai(2026, 12, 7, 12, 0), n_rows=4, attempts=1)
    seed_day(raw, dubai(2026, 11, 30, 12, 0), n_rows=10, attempts=3)  # last month does not count
    assert month_calls(dubai(2026, 12, 20, 9, 0), [raw, old]) == 21
    assert month_calls(dubai(2027, 1, 1, 6, 0), [raw, old]) == 0


def test_no_new_run_from_the_soft_cap(tmp_path):
    seed_day(tmp_path, dubai(2026, 12, 7, 12, 0), n_rows=5, attempts=1)
    now = dubai(2026, 12, 8, 6, 0)
    assert may_start_run(now, [tmp_path], soft_cap=6)
    assert not may_start_run(now, [tmp_path], soft_cap=5)
    assert may_start_run(dubai(2027, 1, 1, 6, 0), [tmp_path], soft_cap=5)  # the month reset


def test_hard_cap_is_never_passed_even_by_retries(tmp_path, cal):
    pts, f = make_points(3), FakeFetch(err(500))
    slot = dubai(2026, 12, 7, 12, 0)
    r = collect_slot(slot, pts, cal, raw_dir=tmp_path, fetch=f, calls_left=6, sleep=NOSLEEP)
    assert f.calls == 6 and r.skipped == "quota" and r.polled == 2  # third point never called
    assert calls_used(read_day(raw_path(tmp_path, slot))) == 6


def test_run_slot_shares_one_cap_between_both_series(tmp_path, cal):
    raw, old = tmp_path / "raw", tmp_path / "old8"
    seed_day(raw, dubai(2026, 12, 1, 12, 0), n_rows=10, attempts=1)
    f = FakeFetch()
    results = run_slot(dubai(2026, 12, 7, 16, 0), make_points(2), cal, raw_dir=raw, fetch=f,
                       old_points=make_points(2), old_dir=old, hard_cap=13)
    assert f.calls == 2 and [r.skipped for r in results] == [None, "quota"]


def test_old_points_go_to_their_own_folder_only_on_weekday_evenings(tmp_path, cal):
    raw, old = tmp_path / "raw", tmp_path / "old8"
    common = dict(raw_dir=raw, fetch=FakeFetch(), old_points=make_points(1), old_dir=old)
    run_slot(dubai(2026, 12, 7, 17, 30), make_points(2), cal, **common)  # Monday evening
    run_slot(dubai(2026, 12, 7, 12, 0), make_points(2), cal, **common)   # Monday noon
    run_slot(dubai(2026, 12, 12, 17, 0), make_points(2), cal, **common)  # Saturday evening
    assert [r["slot_dubai"][11:16] for r in read_day(raw_path(old, dubai(2026, 12, 7, 12, 0)))] == ["17:30"]
    assert not raw_path(old, dubai(2026, 12, 12, 12, 0)).exists()


# ---- loop mode -------------------------------------------------------------
def test_loop_polls_each_slot_and_syncs(tmp_path, cal):
    clock = FakeClock(dubai(2026, 12, 7, 7, 2))  # within the grace of the 07:00 boundary: poll it now
    f, syncs = FakeFetch(), []
    code = run_loop(make_points(2), cal, raw_dir=tmp_path, fetch=f, max_minutes=30, git_sync_minutes=10,
                    clock=clock.now, sleep=clock.sleep, sync=lambda d: syncs.append(clock.now()))
    rows = read_day(raw_path(tmp_path, dubai(2026, 12, 7, 7, 0)))
    assert code == 0 and f.calls == 6  # slots 07:00, 07:15, 07:30
    assert sorted({r["slot_dubai"][11:16] for r in rows}) == ["07:00", "07:15", "07:30"]
    assert len(syncs) >= 2  # at least one periodic sync plus the final one


def test_loop_saves_the_call_before_syncing_and_survives_a_failure(tmp_path, cal):
    clock, order = FakeClock(dubai(2026, 12, 7, 10, 0)), []

    def broken():
        order.append("save")
        raise RuntimeError("bad call file")
    code = run_loop(make_points(1), cal, raw_dir=tmp_path, fetch=FakeFetch(), max_minutes=1,
                    git_sync_minutes=60, clock=clock.now, sleep=clock.sleep,
                    before_sync=broken, sync=lambda d: order.append("sync"))
    assert code == 0 and order == ["save", "sync"]


def test_loop_waits_for_next_boundary_when_started_mid_slot(tmp_path, cal):
    clock = FakeClock(dubai(2026, 12, 7, 7, 8))  # past the 7-minute grace
    run_loop(make_points(1), cal, raw_dir=tmp_path, fetch=FakeFetch(), max_minutes=12,
             git_sync_minutes=None, clock=clock.now, sleep=clock.sleep)
    rows = read_day(raw_path(tmp_path, dubai(2026, 12, 7, 7, 0)))
    assert [r["slot_dubai"][11:16] for r in rows] == ["07:15"]


def test_loop_final_sync_failure_exits_nonzero(tmp_path, cal):
    clock = FakeClock(dubai(2026, 12, 7, 10, 0))

    def bad(d):
        raise collector.GitSyncError("push rejected")
    code = run_loop(make_points(1), cal, raw_dir=tmp_path, fetch=FakeFetch(), max_minutes=1,
                    git_sync_minutes=60, clock=clock.now, sleep=clock.sleep, sync=bad)
    assert code == 1


def test_loop_periodic_failure_is_not_fatal_if_final_succeeds(tmp_path, cal):
    clock = FakeClock(dubai(2026, 12, 7, 10, 0))
    calls = []

    def flaky(d):
        calls.append(1)
        if len(calls) == 1:
            raise collector.GitSyncError("transient")
    code = run_loop(make_points(1), cal, raw_dir=tmp_path, fetch=FakeFetch(), max_minutes=45,
                    git_sync_minutes=10, clock=clock.now, sleep=clock.sleep, sync=flaky)
    assert code == 0 and len(calls) >= 2


def test_loop_missing_key_exits_2(tmp_path, cal):
    clock = FakeClock(dubai(2026, 12, 7, 10, 0))

    def nokey(*a):
        raise tomtom.MissingKeyError("TOMTOM_API_KEY is not set")
    assert run_loop(make_points(1), cal, raw_dir=tmp_path, fetch=FakeFetch(nokey), max_minutes=5,
                    git_sync_minutes=None, clock=clock.now, sleep=clock.sleep) == 2


def test_loop_interrupt_still_runs_final_sync(tmp_path, cal):
    clock = FakeClock(dubai(2026, 12, 7, 10, 0))
    syncs = []

    def script(n, *a):
        raise KeyboardInterrupt
    code = run_loop(make_points(1), cal, raw_dir=tmp_path, fetch=FakeFetch(script), max_minutes=30,
                    git_sync_minutes=60, clock=clock.now, sleep=clock.sleep, sync=lambda d: syncs.append(1))
    assert code == 0 and syncs == [1]


# ---- CLI -------------------------------------------------------------------
def test_main_without_key_exits_2(monkeypatch):
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    assert collector.main(["--loop", "--max-minutes", "0"]) == 2


def test_main_loop_returns_1_when_final_push_fails(monkeypatch, tmp_path):
    monkeypatch.setenv("TOMTOM_API_KEY", SECRET)

    def bad(*a, **k):
        raise collector.GitSyncError("push rejected")
    monkeypatch.setattr(collector, "git_sync", bad)
    monkeypatch.setattr(collector, "_make_fetch", lambda: FakeFetch())  # never touch the network
    monkeypatch.setattr(collector, "CALLS_CSV", tmp_path / "calls.csv")  # nor the repo's data
    assert collector.main(["--loop", "--max-minutes", "0", "--git-sync-minutes", "60",
                           "--raw-dir", str(tmp_path), "--old-dir", str(tmp_path / "old8")]) == 1


# ---- poll groups (shared TomTom segments) -----------------------------------
def _grouped(groups):
    import dataclasses
    return [dataclasses.replace(p, poll_group=g) for p, g in zip(make_points(len(groups)), groups)]


def test_poll_group_polls_once_and_copies(tmp_path, cal):
    pts = _grouped(["A", "A", None, "A"])
    f = FakeFetch()
    r = collect_slot(dubai(2026, 12, 7, 14, 0), pts, cal, raw_dir=tmp_path, fetch=f)
    assert f.calls == 2 and r.calls == 2 and r.polled == 4  # group A once, ungrouped point once
    rows = read_day(raw_path(tmp_path, dubai(2026, 12, 7, 14, 0)))
    by = {x["point_id"]: x for x in rows}
    assert set(by) == {p.point_id for p in pts}
    a = [by[p.point_id] for p in pts if p.poll_group == "A"]
    assert [x["attempts"] for x in a] == ["1", "0", "0"]
    assert len({(x["freeflow_speed_kmph"], x["seg_start_lat"], x["polled_at_utc"]) for x in a}) == 1
    assert calls_used(rows) == 2  # quota counts calls, copies cost nothing


def test_poll_group_error_is_copied_and_quota_uses_groups(tmp_path, cal):
    pts = _grouped(["A", "A", "A"])
    f = FakeFetch(err(404, "nope"))
    r = collect_slot(dubai(2026, 12, 7, 14, 0), pts, cal, raw_dir=tmp_path, fetch=f)
    assert f.calls == 1 and r.errors == 3
    rows = read_day(raw_path(tmp_path, dubai(2026, 12, 7, 14, 0)))
    assert all(x["error"] and x["http_status"] == "404" for x in rows)
    # 3 points but 1 group: fits a 1-call budget
    assert collect_slot(dubai(2026, 12, 7, 14, 15), pts, cal, raw_dir=tmp_path / "b", fetch=FakeFetch(), calls_left=1).polled == 3


def test_capped_month_starts_nothing_and_tells_the_workflow(monkeypatch, tmp_path):
    seed_day(tmp_path, collector.utcnow(), n_rows=1, attempts=MONTHLY_SOFT_CAP)
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("TOMTOM_API_KEY", SECRET)
    monkeypatch.setattr(collector, "_make_fetch", lambda: pytest.fail("a capped month must not poll"))
    args = ["--raw-dir", str(tmp_path), "--old-dir", str(tmp_path / "old8")]
    assert collector.main(["--check-cap", *args]) == 0 and out.read_text() == "open=false\n"
    assert collector.main(["--loop", *args]) == 0
