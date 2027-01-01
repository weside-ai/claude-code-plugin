"""check-version-bump.sh and release_version.sh in throwaway git repos: a PR leaves the plugin version
alone, and the number rises once after the merge, in a PR of its own."""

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
    for name in ("check-version-bump.sh", "release_version.sh", "vercmp.sh"):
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


@pytest.mark.parametrize(("version", "code"), [("9.10.0", 0), ("9.8.9", 1)])
def test_only_a_pr_of_that_one_line_may_raise_it(repo, version, code):
    _git(repo, "checkout", "-qb", "pr")
    _commit(repo, "chore: version", version)
    assert _check(repo).returncode == code
    (repo / PLUGIN).write_text((repo / PLUGIN).read_text().replace('"d"', '"another"'))
    _commit(repo, "chore: more in the same file")
    assert _check(repo).returncode == 1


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


def test_a_merged_branch_counts_with_its_commits_and_the_version_merge_ends_the_range(repo):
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


def _gh(
    tmp_path: Path, waiting: str = "", during: str = ":", fork: bool = False
) -> dict[str, str]:
    """A `gh` that lists one version PR of number `waiting` (a fork's with `fork`) through the
    script's own `--jq` and answers a create; `during` runs while it lists."""
    pr = {
        "headRefName": f"chore/plugin-version-{waiting}",
        "url": "https://example.invalid/pull/7",
        "isCrossRepository": fork,
    }
    (tmp_path / "prs.json").write_text(json.dumps([pr] if waiting else []))
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "gh").write_text(
        f'#!/bin/sh\necho "$1 $2" >> "{tmp_path}/gh.log"\n'
        f'case "$2" in\nlist) {during}\nfor last; do :; done\njq -r "$last" "{tmp_path}/prs.json" ;;\n'
        "create) echo https://example.invalid/pull/1 ;;\nesac\n"
    )
    (bindir / "gh").chmod(0o755)
    return {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}


def _branches(tmp_path: Path) -> list[str]:
    return _git(tmp_path / "origin.git", "branch", "--format=%(refname:short)").splitlines()


def test_it_opens_one_pr_the_check_lets_through_and_leaves_main_and_the_checkout(repo, tmp_path):
    _commit(repo, "feat: a", we__a="a")
    _publish(repo)
    main = _git(repo, "rev-parse", "HEAD")
    (repo / "we" / "a").write_text("unsaved work")
    res = _run(repo, "release_version.sh", **_gh(tmp_path))
    assert res.returncode == 0, res.stderr
    assert "9.9.0 -> 9.10.0: https://example.invalid/pull/1" in res.stdout
    branch = "chore/plugin-version-9.10.0"
    assert sorted(_branches(tmp_path)) == [branch, "main"]
    origin = tmp_path / "origin.git"
    assert _git(origin, "rev-parse", "main") == _git(origin, "rev-parse", f"{branch}^") == main
    assert (repo / "we" / "a").read_text() == "unsaved work"
    assert len(_git(repo, "worktree", "list").splitlines()) == 1
    _git(repo, "checkout", "-q", "--", "we/a")
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "checkout", "-q", "--detach", f"origin/{branch}")
    assert "Version PR: 9.9.0 -> 9.10.0" in _check(repo).stdout
    assert _git(repo, "diff", "--numstat", "main", "HEAD").split() == ["1", "1", str(PLUGIN)]


@pytest.mark.parametrize(("waiting", "code"), [("9.10.0", 0), ("9.9.1", 3)])
def test_a_version_pr_that_waits_gets_no_second_one(repo, tmp_path, waiting, code):
    _commit(repo, "feat: a", we__a="a")
    _publish(repo)
    res = _run(repo, "release_version.sh", **_gh(tmp_path, waiting))
    assert res.returncode == code and "pull/7" in res.stdout + res.stderr
    assert _branches(tmp_path) == ["main"]


@pytest.mark.parametrize("number", ["9.10.0", "9.9.1"])
def test_a_forks_pr_of_that_name_is_neither_recommended_nor_in_the_way(repo, tmp_path, number):
    _commit(repo, "feat: a", we__a="a")
    _publish(repo)
    res = _run(repo, "release_version.sh", **_gh(tmp_path, number, fork=True))
    assert res.returncode == 0 and "pull/7" not in res.stdout + res.stderr, res.stderr
    assert "pull/1" in res.stdout


def test_a_branch_left_without_a_pr_does_not_block_the_next_run(repo, tmp_path):
    """`gh pr create` failed after the push, or the PR was closed and its branch stayed."""
    _commit(repo, "feat: a", we__a="a")
    _publish(repo)
    branch = "chore/plugin-version-9.10.0"
    _git(repo, "push", "-q", "origin", f"HEAD~1:refs/heads/{branch}")
    res = _run(repo, "release_version.sh", **_gh(tmp_path))
    assert res.returncode == 0, res.stderr
    main = _git(repo, "rev-parse", "HEAD")
    assert _git(tmp_path / "origin.git", "rev-parse", f"{branch}^") == main


def test_a_number_main_reached_meanwhile_is_not_released(repo, tmp_path):
    _commit(repo, "fix: a", we__a="a")
    _publish(repo)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(tmp_path / "origin.git"), str(other)], check=True)
    _commit(other, "chore: version 9.9.1", "9.9.1")
    gh = _gh(tmp_path, during=f'git -C "{other}" push -q origin main')
    res = _run(repo, "release_version.sh", **gh)
    assert res.returncode == 1 and "9.9.1 is not above main's 9.9.1" in res.stderr
    assert _branches(tmp_path) == ["main"]
    assert "create" not in (tmp_path / "gh.log").read_text()


def test_a_worker_releases_nothing(repo):
    assert _run(repo, "release_version.sh", WE_ROLE="worker").returncode == 2
