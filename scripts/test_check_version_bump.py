"""check-version-bump.sh and release_version.sh in throwaway git repos: a PR leaves the plugin version
alone, and the number rises once after the merge, in one commit on main."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent
PLUGIN = Path("we/.claude-plugin/plugin.json")


def _git(root: Path, *args: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    done = subprocess.run(
        ["git", *who, *args], cwd=root, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _commit(root: Path, message: str, version: str | None = None, **files: str) -> None:
    for name, text in files.items():
        (root / name.replace("__", "/")).write_text(text)
    if version:
        doc = {"name": "we", "version": version, "description": "d"}
        (root / PLUGIN).write_text(json.dumps(doc, indent=2) + "\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", message)


def _publish(root: Path) -> None:
    _git(root, "push", "-q", "origin", "main")


@pytest.fixture
def repo(tmp_path):
    """A clone with the scripts, its `origin` a bare repo whose main carries 9.9.0."""
    root = tmp_path / "repo"
    (root / PLUGIN).parent.mkdir(parents=True)
    (root / "scripts").mkdir()
    for name in ("check-version-bump.sh", "release_version.sh"):
        shutil.copy(SCRIPTS / name, root / "scripts" / name)
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    _git(root, "config", "user.name", "t")
    _git(root, "config", "user.email", "t@example.invalid")
    _commit(root, "feat: start", "9.8.0")
    _commit(root, "chore: version 9.9.0", "9.9.0")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    _git(root, "remote", "add", "origin", str(origin))
    _publish(root)
    return root


def _run(root: Path, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
    full = {**{k: v for k, v in os.environ.items() if k != "WE_ROLE"}, **env}
    return subprocess.run(
        ["bash", f"scripts/{script}", *args],
        cwd=root,
        env=full,
        capture_output=True,
        text=True,
        check=False,
    )


# ---- the check


def _check(root: Path) -> subprocess.CompletedProcess:
    return _run(root, "check-version-bump.sh")


def test_a_pr_without_a_version_passes_also_once_main_moved_on(repo):
    _git(repo, "checkout", "-qb", "pr")
    _commit(repo, "feat: a", we__a="a")
    assert _check(repo).returncode == 0
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "chore: version 9.10.0", "9.10.0")
    _publish(repo)
    _git(repo, "checkout", "-q", "pr")
    assert _check(repo).returncode == 0
    _git(repo, "merge", "-q", "-m", "chore: merge main", "main")
    assert _check(repo).returncode == 0


@pytest.mark.parametrize("version", ["9.10.0", "9.8.0"])
def test_a_pr_with_a_version_of_its_own_fails(repo, version):
    _git(repo, "checkout", "-qb", "pr")
    _commit(repo, "feat: a", version, we__a="a")
    res = _check(repo)
    assert res.returncode == 1
    assert "Set it back to 9.9.0" in res.stdout and "release_version.sh" in res.stdout


# ---- the release


@pytest.mark.parametrize(
    ("messages", "want"),
    [
        (["fix: a"], "9.9.1"),
        (["feat(board): a", "fix: b"], "9.10.0"),
        (["docs: how a feat: reads"], "9.9.1"),
        (["feat: a", "refactor(x)!: b"], "10.0.0"),
        (["fix: a\n\nBREAKING CHANGE: the verb is gone"], "10.0.0"),
        (["fix: a\n\nthis is no BREAKING CHANGE: nothing moved"], "9.9.1"),
    ],
)
def test_the_number_follows_the_commits_since_the_last_one(repo, messages, want):
    for n, message in enumerate(messages):
        _commit(repo, message, we__a=str(n))
    _publish(repo)
    res = _run(repo, "release_version.sh", "--dry-run")
    assert (res.returncode, res.stdout.strip()) == (0, f"9.9.0 -> {want}"), res.stderr


def test_a_merged_branch_counts_with_its_commits_and_a_version_merge_ends_the_range(repo):
    _git(repo, "checkout", "-qb", "pr")
    _commit(repo, "feat: a", we__a="a")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "fix: the PR's title", "pr")
    _publish(repo)
    assert "-> 9.10.0" in _run(repo, "release_version.sh", "--dry-run").stdout
    _git(repo, "checkout", "-qb", "version")
    _commit(repo, "chore: version 9.10.0", "9.10.0")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "chore: version 9.10.0", "version")
    _publish(repo)
    assert "nothing to release" in _run(repo, "release_version.sh").stdout


def _hook(folder: Path, name: str, body: str) -> None:
    (folder / "hooks").mkdir(exist_ok=True)
    (folder / "hooks" / name).write_text(f"#!/bin/sh\nunset GIT_DIR GIT_WORK_TREE\n{body}\n")
    (folder / "hooks" / name).chmod(0o755)


def _origin(tmp_path: Path, *args: str) -> str:
    return _git(tmp_path / "origin.git", *args)


def _main_moves(repo: Path, tmp_path: Path, times: int, message: str = "feat: b") -> None:
    """Another clone pushes `message` right before each of the script's first `times` pushes."""
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(tmp_path / "origin.git"), str(other)], check=True)
    body = f"""
n=$(cat "{tmp_path}/n" 2>/dev/null || echo 0)
[ "$n" -lt {times} ] || exit 0
echo $((n + 1)) > "{tmp_path}/n"
cd "{other}" && echo "$n" > we/b && git add -A
git -c user.name=t -c user.email=t@example.invalid commit -qm "{message}" && git push -q origin main"""
    _hook(repo / ".git", "pre-push", body)


def test_it_pushes_one_commit_of_one_line_and_leaves_the_checkout_alone(repo, tmp_path):
    _commit(repo, "feat: a", we__a="a")
    _publish(repo)
    before = _git(repo, "rev-parse", "HEAD")
    (repo / "we" / "a").write_text("unsaved work")
    res = _run(repo, "release_version.sh")
    assert res.returncode == 0, res.stderr
    assert "9.9.0 -> 9.10.0 on main" in res.stdout
    assert _origin(tmp_path, "rev-parse", "main^") == before
    changed = _origin(tmp_path, "diff", "--numstat", before, "main").split()
    assert changed == ["1", "1", str(PLUGIN)]
    assert _origin(tmp_path, "branch", "--format=%(refname:short)") == "main"
    assert (repo / "we" / "a").read_text() == "unsaved work"
    assert _git(repo, "rev-parse", "HEAD") == before
    assert len(_git(repo, "worktree", "list").splitlines()) == 1
    assert "nothing to release" in _run(repo, "release_version.sh").stdout


@pytest.mark.parametrize("args", [(), ("--dry-run",)])
def test_a_worker_releases_nothing(repo, tmp_path, args):
    _commit(repo, "feat: a", we__a="a")
    _publish(repo)
    before = _origin(tmp_path, "rev-parse", "main")
    assert _run(repo, "release_version.sh", *args, WE_ROLE="worker").returncode == 2
    assert _origin(tmp_path, "rev-parse", "main") == before


def test_a_main_that_moved_on_is_read_again_and_keeps_its_commits(repo, tmp_path):
    _commit(repo, "fix: a", we__a="a")
    _publish(repo)
    _main_moves(repo, tmp_path, times=2)
    res = _run(repo, "release_version.sh")
    assert res.returncode == 0, res.stderr
    assert "9.9.0 -> 9.10.0 on main" in res.stdout  # the feat that came meanwhile counts
    subjects = _origin(tmp_path, "log", "--format=%s", "-4", "main").splitlines()
    assert subjects == ["chore: version 9.10.0", "feat: b", "feat: b", "fix: a"]


def test_it_gives_up_after_three_tries_without_a_forced_push(repo, tmp_path):
    _commit(repo, "fix: a", we__a="a")
    _publish(repo)
    _main_moves(repo, tmp_path, times=9)
    res = _run(repo, "release_version.sh")
    assert res.returncode == 1 and "each of 3 tries" in res.stderr
    assert (tmp_path / "n").read_text().strip() == "3"
    subjects = _origin(tmp_path, "log", "--format=%s", "-4", "main").splitlines()
    assert subjects == ["feat: b"] * 3 + ["fix: a"]


def test_a_refused_push_ends_at_once_with_its_reason(repo, tmp_path):
    _commit(repo, "fix: a", we__a="a")
    _publish(repo)
    before = _origin(tmp_path, "rev-parse", "main")
    log = tmp_path / "tries"
    _hook(
        tmp_path / "origin.git", "pre-receive", f'echo x >> "{log}"\necho "rule: no" >&2\nexit 1'
    )
    res = _run(repo, "release_version.sh")
    assert (
        res.returncode == 1 and "the push was refused" in res.stderr and "rule: no" in res.stderr
    )
    assert log.read_text() == "x\n"
    assert _origin(tmp_path, "rev-parse", "main") == before


@pytest.mark.parametrize(
    "change",
    [
        "echo more > we/extra && git add we/extra",
        'sed -i.bak \'s/"d"/"other"/\' we/.claude-plugin/plugin.json && git add we/.claude-plugin/plugin.json',
    ],
)
def test_a_commit_of_more_than_the_version_line_is_not_pushed(repo, tmp_path, change):
    """A commit hook that fixes files is the way more than the one line gets in."""
    _commit(repo, "fix: a", we__a="a")
    _publish(repo)
    before = _origin(tmp_path, "rev-parse", "main")
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-commit").write_text(f"#!/bin/sh\n{change}\n")
    (hooks / "pre-commit").chmod(0o755)
    res = _run(repo, "release_version.sh")
    assert res.returncode == 1 and "more than the version line" in res.stderr, res.stderr
    assert _origin(tmp_path, "rev-parse", "main") == before
