"""crew_circle.py: which circle a directory belongs to, and when `/we:setup` may ask for one."""

import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import context_load
import crew_circle
import worker_launch


def git(path, *args):
    subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


def config(folder, circle=None, **more):
    (folder / ".weside").mkdir(parents=True, exist_ok=True)
    doc = {**more, **({"weside": {"circle_id": circle}} if circle is not None else {})}
    (folder / ".weside" / "config.json").write_text(json.dumps(doc))


def repo(path, circle=None, with_config=True):
    path.mkdir(parents=True)
    git(path, "init", "-q")
    git(path, "commit", "-q", "--allow-empty", "-m", "c")
    if with_config:
        config(path, circle)
    return path


def test_the_main_checkout_names_the_circle(tmp_path):
    """AC 2, 30: a worktree, a subfolder, a repo with its own number, one with none, a folder."""
    base = tmp_path / "work"
    base.mkdir()
    config(base, 5)
    own = repo(base / "own", 7)
    (own / "src" / "deep").mkdir(parents=True)
    git(own, "worktree", "add", "-q", str(base / "own-branch"), "-b", "b")  # no config on it
    keyless = repo(base / "keyless")
    bare = repo(base / "bare", with_config=False)
    (base / "plain").mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    config(own / "src", 9)  # a config inside the repo is not the main checkout's

    assert crew_circle.circle_of(own) == 7
    assert crew_circle.circle_of(own / "src" / "deep") == 7
    assert crew_circle.circle_of(base / "own-branch") == 7
    assert crew_circle.checkout_of(base / "own-branch") == own.resolve()
    assert crew_circle.circle_of(keyless) is None  # its file ends the search
    assert crew_circle.circle_of(bare) == 5
    assert crew_circle.circle_of(base / "plain") == 5
    assert crew_circle.checkout_of(base / "plain") == (base / "plain").resolve()
    assert crew_circle.circle_of(outside) is None
    for gone in (base / "removed", "relative", "", None):
        assert crew_circle.circle_of(gone) is None


@pytest.mark.parametrize("value", ["7", 0, -3, True, 7.0, [7], {"id": 7}])
def test_only_a_positive_number_is_a_circle(tmp_path, value):
    config(tmp_path, value)
    assert crew_circle.circle_of(tmp_path) is None


def test_a_doubt_is_no_answer(tmp_path, monkeypatch):
    """A half-written config, and a worktree whose repo git does not name, never fall through to
    the folder above."""
    config(tmp_path, 5)
    own = repo(tmp_path / "own", 7)
    git(own, "worktree", "add", "-q", str(tmp_path / "tree"), "-b", "b")
    (own / ".weside" / "config.json").write_text('{"weside": {"circle_id": 7')
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(own)
    monkeypatch.setattr(context_load, "main_worktree", lambda path: path)  # git timed out
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(tmp_path / "tree")


def test_a_worktree_of_a_submodule_or_a_bare_repo_is_a_doubt(tmp_path):
    """Neither leads back to a main checkout, and the folder above must not answer for them."""
    base = tmp_path / "work"
    base.mkdir()
    config(base, 5)
    source, top = repo(base / "source", with_config=False), repo(base / "top", 7)
    git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "sub")
    config(top / "sub")
    git(top / "sub", "worktree", "add", "-q", str(base / "sub-tree"), "-b", "b")
    git(base, "clone", "-q", "--bare", str(source), str(base / "store.git"))
    git(base / "store.git", "worktree", "add", "-q", str(base / "bare-tree"), "-b", "b")
    git(base, "clone", "-q", "--bare", str(source), str(base / "hub" / ".git"))
    git(base / "hub" / ".git", "worktree", "add", "-q", str(base / "hub-tree"), "-b", "b")
    assert crew_circle.circle_of(top / "sub") is None
    for tree in ("sub-tree", "bare-tree"):
        (base / tree / "deep").mkdir()
        for place in (base / tree, base / tree / "deep", crew_circle.checkout_of(base / tree)):
            with pytest.raises(crew_circle.CircleUnreadableError):
                crew_circle.circle_of(place)
    assert crew_circle.checkout_of(base / "hub-tree") == (base / "hub").resolve()


CIRCLES = {
    "circles": [
        {"id": 1, "name": "Private", "is_default": True, "live_memory_count": 9},
        {"id": 7, "name": "Harbour", "is_default": False, "live_memory_count": 2},
    ]
}


@pytest.mark.parametrize("case", ["no collector", "no cli", "not logged in", "all there"])
def test_setup_asks_only_where_a_choice_leads_somewhere(
    tmp_path, monkeypatch, own_state_dir, case
):
    """AC 1, 15: collector, CLI and login; the default circle is never offered."""
    config(tmp_path, 7)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    called = tmp_path / "called"
    fake = bin_dir / "weside"
    if case != "no cli":
        code = 1 if case == "not logged in" else 0
        fake.write_text(
            f"#!/bin/sh\necho x >> {called}\necho '{json.dumps(CIRCLES)}'\nexit {code}\n"
        )
        fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin")
    lock = own_state_dir / "crew" / "collector.lock"
    lock.parent.mkdir(parents=True)
    lock.touch()  # a lock file nobody holds is no collector
    with lock.open() as held:
        if case != "no collector":
            fcntl.flock(held, fcntl.LOCK_EX)
        got = crew_circle.may_ask(tmp_path)
    if case == "all there":
        assert got == {
            "ask": True,
            "why": "",
            "current": 7,
            "circles": [{"id": 7, "name": "Harbour"}],
        }
    else:
        assert got["ask"] is False and got["why"] and got["circles"] == []
    assert called.exists() == (case in ("not logged in", "all there"))


def test_a_worktree_answers_like_the_launcher(tmp_path):
    """`checkout_of` and `worker_launch.main_checkout` name one main checkout."""
    own = repo(tmp_path / "own", 7)
    assert crew_circle.checkout_of(own) == worker_launch.main_checkout(own).resolve()
