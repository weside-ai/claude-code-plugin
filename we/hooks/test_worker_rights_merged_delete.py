"""A worker deletes a merged remote branch: `worker_rights.merged_delete_refusal` through `never`,
against a local bare origin and a fake `gh pr list`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import worker_rights as wr  # noqa: E402

# `gh pr list --head <b> …`: the open PRs of <b> from $FAKE_GH_OPEN ({branch: [numbers]}), exit 1
# when $FAKE_GH_FAIL is set
FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if os.environ.get("FAKE_GH_FAIL"):
    print("gh: network down", file=sys.stderr); sys.exit(1)
if args[:2] == ["pr", "list"]:
    head = args[args.index("--head") + 1]
    table = json.loads(os.environ.get("FAKE_GH_OPEN") or "{}")
    print(json.dumps([{"number": n} for n in table.get(head, [])])); sys.exit(0)
sys.exit(0)
"""
PUSH = "git push origin"


def _git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A checkout on a feature branch with origin a bare repo: `feat/done` is in main, `feat/open`
    has a commit main lacks, `feat/stale` was merged as fetched but got a commit on origin since."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "gh").write_text(FAKE_GH)
    (bindir / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.delenv("FAKE_GH_FAIL", raising=False)
    monkeypatch.delenv("FAKE_GH_OPEN", raising=False)
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    _git(work, "commit", "-q", "--allow-empty", "-m", "base")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "branch", "feat/done")
    _git(work, "branch", "feat/stale")
    _git(work, "checkout", "-q", "-b", "feat/open")
    _git(work, "commit", "-q", "--allow-empty", "-m", "unmerged")
    _git(work, "checkout", "-q", "main")
    _git(work, "push", "-q", "origin", "main", "feat/done", "feat/open", "feat/stale")
    _git(work, "fetch", "-q", "origin")
    _git(work, "remote", "set-head", "origin", "main")
    # a commit lands on origin's feat/stale after this checkout fetched it
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", "-b", "feat/stale", str(origin), str(other))
    _git(other, "commit", "-q", "--allow-empty", "-m", "late")
    _git(other, "push", "-q", "origin", "feat/stale")
    _git(work, "checkout", "-q", "-b", "feat/mine")
    return work


def never(repo, command):
    return wr.never(command, str(repo), {})


@pytest.mark.parametrize(
    "command",
    [
        f"{PUSH} --delete feat/done",
        f"{PUSH} -d feat/done",
        f"{PUSH} :feat/done",
        f"{PUSH} :refs/heads/feat/done",
        "git push --delete origin feat/done",
        f"cd . && {PUSH} --delete feat/done",
        f"{PUSH} --delete feat/done 2>&1",
        f"cd . && {PUSH} --delete feat/done 2>&1",
        f"cd . && {PUSH} --delete feat/done 2>&1 | tail -1",
        # chained beside other plain commands, after a push or a merge
        f"{PUSH} feat/mine && {PUSH} --delete feat/done && echo ok",
        f"gh pr view 7; {PUSH} --delete feat/done; {PUSH} :feat/done",
        f"cd .; {PUSH} --delete feat/done",
    ],
)
def test_a_merged_branch_passes(repo, command):
    assert never(repo, command) is None


def test_a_merged_branch_passes_from_a_main_checkout(repo):
    """The deletion sends no ref, so the main-checkout brake does not hold it."""
    _git(repo, "checkout", "-q", "main")
    assert never(repo, f"{PUSH} --delete feat/done") is None
    # a plain push from there still is one
    assert never(repo, "git push").startswith("main (a git push from main")


@pytest.mark.parametrize(
    ("command", "env", "reason"),
    [
        (f"{PUSH} --delete feat/open", {}, "feat/open ("),  # not merged
        (f"{PUSH} --delete feat/stale", {}, "feat/stale ("),  # merged as fetched, not on origin
        (f"{PUSH} --delete main", {}, "main is a protected branch"),
        (f"{PUSH} :master", {}, "master is a protected branch"),
        (f"{PUSH} --delete feat/done", {"FAKE_GH_OPEN": '{"feat/done": [12]}'}, "open PR #12"),
        (f"{PUSH} --delete feat/done", {"FAKE_GH_FAIL": "1"}, "could not be read"),
        (f"{PUSH} --delete feat/done feat/open", {}, "feat/open ("),  # one of two unmerged
        (f"{PUSH} --delete feat/gone feat/open", {}, "feat/open ("),  # gone, and one unmerged
        (f"{PUSH} --delete --force feat/done", {}, "without --force"),
        (f"{PUSH} feat/mine :feat/done", {}, "feat/mine is no deletion"),
        ("git push upstream --delete feat/done", {}, "remote origin"),
        # red arms of the written forms: the merge check still runs on them
        (f"cd . && {PUSH} --delete feat/open", {}, "feat/open ("),
        (f"cd . && {PUSH} --delete feat/open 2>&1", {}, "feat/open ("),
        (f"{PUSH} --delete feat/open 2>&1", {}, "feat/open ("),
        (f"cd . && {PUSH} --delete main 2>&1", {}, "main is a protected branch"),
        # what is still no form of its own
        (f"{PUSH} --delete feat/done && {PUSH} --delete feat/open", {}, "feat/open ("),
        (f"{PUSH} feat/mine; {PUSH} --delete main; echo", {}, "main is a protected branch"),
        (f"cd . && {PUSH} --delete feat/open 2>&1 | tail -1", {}, "feat/open ("),
        (f"{PUSH} --delete feat/done 2>&1 | xargs echo", {}, "only as a plain"),
        (f"cd $X && {PUSH} --delete feat/done", {}, "only as a plain"),
    ],
)
def test_a_deletion_that_does_not_hold_is_refused(repo, monkeypatch, command, env, reason):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    found = never(repo, command)
    assert found and found.startswith("delete (git push "), found
    assert reason in found, found


def test_a_deletion_that_holds_does_not_open_a_push_beside_it(repo):
    _git(repo, "checkout", "-q", "main")
    found = never(repo, f"{PUSH} --delete feat/done && git push")
    assert found and found.startswith("main (a git push from main"), found


def test_the_settings_carry_no_deletion_deny_rule():
    """A merged branch passes, so the permission layer must not deny what the gate allows."""
    rules = wr.never_rules()
    assert not [r for r in rules if "push" in r and ("--del" in r or " -d " in r or " :" in r)]


def _forget(repo, *branches):
    for b in branches:
        _git(repo, "update-ref", "-d", f"refs/remotes/origin/{b}")


def test_a_branch_gone_from_origin_passes_and_is_said(repo, tmp_path):
    """90 of 215 denials hit a branch the merge had already deleted, known here or not."""
    assert never(repo, f"{PUSH} --delete feat/gone") is None
    assert wr.NOTES == ["already deleted on origin: feat/gone"]
    _git(tmp_path / "origin.git", "branch", "-D", "feat/open")  # still tracked in this checkout
    assert never(repo, f"{PUSH} --delete feat/open feat/done") is None
    assert wr.NOTES == ["already deleted on origin: feat/open"]
    assert never(repo, "git status") is None and wr.NOTES == []


def test_the_hook_says_already_deleted_without_deciding(repo):
    payload = {
        "tool_name": "Bash",
        "hook_event_name": "PreToolUse",
        "cwd": str(repo),
        "tool_input": {"command": f"{PUSH} --delete feat/gone"},
    }
    out = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("worker_rights_gate.py"))],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "WE_ROLE": "worker"},
    ).stdout
    assert json.loads(out)["hookSpecificOutput"] == {
        "hookEventName": "PreToolUse",
        "additionalContext": "already deleted on origin: feat/gone",
    }


def test_a_branch_unknown_here_is_fetched_and_judged(repo, monkeypatch):
    _forget(repo, "feat/done", "feat/open", "feat/stale")
    assert never(repo, f"{PUSH} --delete feat/done") is None and wr.NOTES == []
    for branch in ("feat/open", "feat/stale"):
        assert "is not merged into origin/main" in never(repo, f"{PUSH} --delete {branch}")
    _forget(repo, "feat/done")
    monkeypatch.setenv("FAKE_GH_OPEN", '{"feat/done": [12]}')
    assert "open PR #12" in never(repo, f"{PUSH} --delete feat/done")


def test_an_unreadable_origin_still_refuses(repo, tmp_path):
    (tmp_path / "origin.git").rename(tmp_path / "away.git")
    assert "git ls-remote origin failed" in never(repo, f"{PUSH} --delete feat/gone")


@pytest.mark.parametrize(
    "command",
    [
        "env {p} --delete feat/done",
        "timeout 60 {p} -d feat/done",
        "GH_X=1 {p} :feat/done",
        'bash -c "{p} --delete feat/done"',
        "echo $(date) && {p} --delete feat/done",
        "git -c advice.pushUpdateRejected=false push origin --delete feat/done",
        "cd {repo} && env {p} --delete feat/done",
    ],
)
def test_a_merged_branch_passes_in_any_spelling(repo, command):
    assert never(repo, command.format(p=PUSH, repo=repo)) is None


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("env {p} --delete feat/open", "feat/open ("),
        ('bash -c "{p} --delete feat/open"', "feat/open ("),
        ("timeout 60 {p} --delete main", "main is a protected branch"),
        ("env {p} --delete $B", "names no branch"),
        ("{p} --delete $B", "names no branch"),
        ("cd $X && env {p} --delete feat/done", "only as a plain"),
        ("cd sub && env {p} --delete feat/done", "only as a plain"),
        ("GIT_DIR=/x {p} --delete feat/done", "only as a plain"),
        ("git -c remote.origin.url=/x push origin --delete feat/done", "only as a plain"),
        ("env {p} --delete feat/done && env {p} feat/mine", "only as a plain"),
        ("git remote set-url origin /x && env {p} --delete feat/done", "only as a plain"),
        ("git config remote.origin.url /x && env {p} --delete feat/done", "only as a plain"),
        ("git -C /x remote -v && env {p} --delete feat/done", "only as a plain"),
    ],
)
def test_another_spelling_is_judged_like_the_plain_one(repo, command, reason):
    found = never(repo, command.format(p=PUSH))
    assert found and found.startswith("delete (git push ") and reason in found, found


@pytest.mark.parametrize(
    "command",
    [
        "cd $WT && {p} feat/mine",
        "env {p} -u feat/mine",
        "cd $WT && {p} HEAD:feat/mine 2>&1 | tail -3",
        'git -C "$WT" push --force-with-lease origin feat/mine',
    ],
)
def test_an_unread_tree_passes_a_named_other_branch(repo, command):
    _git(repo, "checkout", "-q", "main")
    assert never(repo, command.format(p=PUSH)) is None


@pytest.mark.parametrize(
    ("command", "item"),
    [
        ("cd $WT && git push", "main (a git push from main"),
        ("cd $WT && {p} HEAD", "main (a git push from main"),
        ("cd $WT && {p} $B", "main (a git push from main"),
        ("cd $WT && {p} feat/mine && git push", "main (a git push from main"),
        ("cd $WT && {p} v1.2.3", "main (a git push from main"),
        ("cd $WT && {p} release-1", "main (a git push from main"),
        ("cd $WT && {p} develop", "main (a git push from main"),
        ("echo main | xargs {p} feat/mine", "main (a git push from main"),
        ("parallel -a names {p} feat/mine", "main (a git push from main"),
        ("cd $WT && HOME=/x {p} feat/mine", "main (a git push from main"),
        ("cd $WT && XDG_CONFIG_HOME=/x {p} feat/mine", "main (a git push from main"),
        ("cd $WT && git -c include.path=/x push origin feat/mine", "main (a git push from main"),
        ("cd $WT && GIT_DIR=/x {p} feat/mine", "main (a git push from main"),
        ("cd $WT && {p} --all", "main (git push --all)"),
        ("cd $WT && {p} main", "main (git push to main)"),
        ("cd $WT && {p} HEAD:refs/heads/develop", "main (a git push from main"),
        ("cd $WT && {p} HEAD:refs/heads/main", "main (git push to main)"),
        ("env {p} +feat/mine:main", "main (git push to main)"),
        ("cd $WT && {p} tag v1", "guard bypass (git push of a tag)"),
        ("cd $WT && git commit --no-verify -m x && {p} feat/mine", "guard bypass (git commit"),
        ("cd $WT && gh secret set X && {p} feat/mine", "secrets (gh secret)"),
        ("cd $WT && {p} feat/mine && gh pr merge 1 --admin", "merge (gh pr merge --admin)"),
        ("cd {repo} && {p} feat/mine", "main (a git push from main"),
    ],
)
def test_an_unread_tree_keeps_its_refusals(repo, command, item):
    _git(repo, "checkout", "-q", "main")
    found = never(repo, command.format(p=PUSH, repo=repo))
    assert found and found.startswith(item), found
