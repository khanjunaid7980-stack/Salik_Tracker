import os
import subprocess
from pathlib import Path

import pytest

from salik.collector import GIT_IDENTITY, GitSyncError, git_sync

NOSLEEP = lambda s: None
N = len(GIT_IDENTITY) + 1  # index of the git subcommand in the argv


class FakeGit:
    """Records git commands; ``rc`` maps a subcommand to a return code or a list of codes."""

    def __init__(self, rc=None, branch="work"):
        self.cmds, self.rc, self.branch = [], rc or {}, branch

    def __call__(self, args, **kw):
        sub = args[N:]
        self.cmds.append(sub)
        key = sub[0]
        code = self.rc.get(key, 0)
        if isinstance(code, list):
            code = code.pop(0)
        out = self.branch if key == "rev-parse" else ""
        return subprocess.CompletedProcess(args, code, stdout=out, stderr="remote said no")

    def count(self, name):
        return sum(1 for c in self.cmds if c[0] == name)


def test_push_always_fails_raises_after_three_attempts():
    g = FakeGit({"push": 1, "diff": 1})
    sleeps = []
    with pytest.raises(GitSyncError, match="push failed after 3 attempts"):
        git_sync(Path("."), run=g, sleep=sleeps.append)
    assert g.count("push") == 3 and g.count("pull") == 3 and sleeps == [2, 4]


def test_pull_conflict_aborts_rebase_and_raises():
    g = FakeGit({"pull": 1, "diff": 1})
    with pytest.raises(GitSyncError):
        git_sync(Path("."), run=g, sleep=NOSLEEP)
    assert g.count("rebase") == 3 and g.count("push") == 0


def test_succeeds_on_second_attempt():
    g = FakeGit({"push": [1, 0], "diff": 1})
    git_sync(Path("."), run=g, sleep=NOSLEEP)
    assert g.count("push") == 2 and g.count("commit") == 1


def test_nothing_staged_skips_commit_but_still_pushes_pending_commits():
    g = FakeGit({"diff": 0})
    git_sync(Path("."), run=g, sleep=NOSLEEP)
    assert g.count("commit") == 0 and g.count("push") == 1


def test_detached_head_refuses():
    with pytest.raises(GitSyncError, match="detached"):
        git_sync(Path("."), run=FakeGit({"diff": 1}, branch="HEAD"), sleep=NOSLEEP)


def test_only_existing_data_paths_are_staged(tmp_path):
    (tmp_path / "data" / "raw").mkdir(parents=True)
    g = FakeGit({"diff": 1})
    git_sync(tmp_path, run=g, sleep=NOSLEEP)
    assert g.cmds[0] == ["add", "--", "data/raw"]
    (tmp_path / "data" / "calls.csv").write_text("")
    g = FakeGit({"diff": 1})
    git_sync(tmp_path, run=g, sleep=NOSLEEP)
    assert g.cmds[0] == ["add", "--", "data/raw", "data/calls.csv"]


# ---- real git against a local bare remote (no network) --------------------
def sh(cwd, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd,
                          check=True, capture_output=True, text=True, env=env)


@pytest.fixture
def repo(tmp_path):
    remote = tmp_path / "remote.git"
    sh(tmp_path, "init", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    sh(tmp_path, "clone", str(remote), str(work))
    sh(work, "checkout", "-b", "main")
    (work / "README").write_text("x")
    sh(work, "add", "README")
    sh(work, "commit", "-m", "init")
    sh(work, "push", "-u", "origin", "main")
    return remote, work


def test_real_git_sync_pushes_data(repo):
    remote, work = repo
    f = work / "data" / "raw" / "2026" / "12" / "2026-12-07.csv"
    f.parent.mkdir(parents=True)
    f.write_text("a,b\n1,2\n")
    git_sync(work, sleep=NOSLEEP)
    assert "data/raw/2026/12/2026-12-07.csv" in sh(remote, "ls-tree", "-r", "--name-only", "main").stdout


def test_real_git_sync_fails_loudly_when_remote_rejects(repo):
    remote, work = repo
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho rejected >&2\nexit 1\n")
    hook.chmod(0o755)
    f = work / "data" / "raw" / "x.csv"
    f.parent.mkdir(parents=True)
    f.write_text("a\n1\n")
    with pytest.raises(GitSyncError):
        git_sync(work, sleep=NOSLEEP)
    # the data is still safe in a local commit
    assert "data/raw/x.csv" in sh(work, "ls-tree", "-r", "--name-only", "HEAD").stdout


def test_real_git_sync_rebases_over_remote_changes(repo, tmp_path):
    remote, work = repo
    other = tmp_path / "other"
    sh(tmp_path, "clone", str(remote), str(other))
    (other / "other.txt").write_text("y")
    sh(other, "add", "other.txt")
    sh(other, "commit", "-m", "other")
    sh(other, "push", "origin", "main")
    f = work / "data" / "raw" / "y.csv"
    f.parent.mkdir(parents=True)
    f.write_text("a\n1\n")
    git_sync(work, sleep=NOSLEEP)
    files = sh(remote, "ls-tree", "-r", "--name-only", "main").stdout
    assert "other.txt" in files and "data/raw/y.csv" in files
