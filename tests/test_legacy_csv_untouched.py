"""Nothing in the new code may write to data/traffic_log.csv (legacy, read-only history)."""
import builtins
import hashlib
import io
import os
import pathlib
import re
from pathlib import Path

import pytest

from salik import collector, verdict
from salik.config import REPO_ROOT
from tests.conftest import dubai
from tests.helpers import FakeClock, FakeFetch, make_points
from tools import migrate_legacy, probe_gates

LEGACY = (REPO_ROOT / "data" / "traffic_log.csv").resolve()


def _is_legacy(p) -> bool:
    try:
        return Path(p).resolve() == LEGACY
    except TypeError:  # a file descriptor
        return False


@pytest.fixture
def guard(monkeypatch):
    """Fail on any write/append open, remove or rename of the legacy CSV."""
    real_open, real_path_open = builtins.open, pathlib.Path.open

    def check(file, mode):
        if _is_legacy(file) and any(c in mode for c in "wax+"):
            raise AssertionError(f"legacy CSV opened with mode {mode!r}")

    def g_open(file, mode="r", *a, **k):
        check(file, mode)
        return real_open(file, mode, *a, **k)

    def g_path_open(self, mode="r", *a, **k):
        check(self, mode)
        return real_path_open(self, mode, *a, **k)

    def deny(real):
        def f(path, *a, **k):
            if _is_legacy(path) or any(_is_legacy(x) for x in a if isinstance(x, (str, os.PathLike))):
                raise AssertionError("legacy CSV removed or renamed")
            return real(path, *a, **k)
        return f

    monkeypatch.setattr(builtins, "open", g_open)
    monkeypatch.setattr(io, "open", g_open)
    monkeypatch.setattr(pathlib.Path, "open", g_path_open)
    for name in ("remove", "unlink", "rename", "replace"):
        monkeypatch.setattr(os, name, deny(getattr(os, name)))


def test_guard_itself_catches_writes(guard):
    for mode in ("w", "a", "r+", "x"):
        with pytest.raises(AssertionError):
            open(LEGACY, mode)
    with pytest.raises(AssertionError):
        LEGACY.open("a")
    with pytest.raises(AssertionError):
        LEGACY.write_text("x")
    with pytest.raises(AssertionError):
        os.remove(LEGACY)
    with open(LEGACY) as fh:  # reading is fine
        assert fh.readline().startswith("timestamp")


def test_new_code_paths_never_write_legacy_csv(guard, tmp_path, cal):
    before = hashlib.sha256(LEGACY.read_bytes()).hexdigest()
    clock = FakeClock(dubai(2026, 12, 7, 10, 0))
    collector.run_loop(make_points(2), cal, raw_dir=tmp_path / "raw", fetch=FakeFetch(), max_minutes=20,
                       git_sync_minutes=None, clock=clock.now, sleep=clock.sleep)
    probe_gates.run(tmp_path / "probe.md", fetch=FakeFetch())
    migrate_legacy.migrate(migrate_legacy.SRC, tmp_path / "v1.csv")
    verdict.save(tmp_path / "calls.csv", now=dubai(2026, 12, 7, 10, 0))
    assert hashlib.sha256(LEGACY.read_bytes()).hexdigest() == before


def test_only_known_readers_reference_the_legacy_file():
    allowed = {"salik/collector.py", "salik/verdict.py", "tools/migrate_legacy.py"}  # docstring / read-only
    found = set()
    for folder in ("salik", "tools"):
        for p in (REPO_ROOT / folder).rglob("*.py"):
            if re.search(r"traffic_log\.csv", p.read_text()):
                found.add(str(p.relative_to(REPO_ROOT)))
    assert found <= allowed, f"unexpected references: {found - allowed}"
