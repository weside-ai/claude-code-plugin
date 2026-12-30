"""crew_circle.py: which circle a directory belongs to, and when `/we:setup` may ask for one."""

import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import crew_circle
import crew_lookup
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


def repo(path, circle=None, with_config=True, crew=True, repos=()):
    """A repo with the origin `acme/<folder>`; with `crew` a main repo that lists `repos`."""
    path.mkdir(parents=True)
    git(path, "init", "-q")
    git(path, "commit", "-q", "--allow-empty", "-m", "c")
    git(path, "remote", "add", "origin", f"https://github.com/acme/{path.name}")
    if with_config:
        config(path, circle)
    if crew:
        (path / ".weside").mkdir(exist_ok=True)
        (path / ".weside" / "crew.json").write_text(json.dumps({"repos": list(repos)}))
    return path


@pytest.fixture
def directory(own_state_dir):
    """`name(*mains)` writes the directory of main repos."""
    own_state_dir.mkdir()

    def name(*mains):
        doc = {"crews": [str(m) for m in mains]}
        (own_state_dir / "crews.json").write_text(json.dumps(doc))

    return name


def test_the_crews_main_checkout_names_the_circle(tmp_path, directory):
    """AC 2: worktree, subfolder, listed repo; a listed repo's own number and a folder above count
    for nothing."""
    base = tmp_path / "work"
    base.mkdir()
    config(base, 5)
    own = repo(base / "own", 7, repos=["acme/listed"])
    directory(own)
    (own / "src" / "deep").mkdir(parents=True)
    git(own, "worktree", "add", "-q", str(base / "own-branch"), "-b", "b")  # no config on it
    config(own / "src", 9)
    listed = repo(base / "listed", 8, crew=False)
    git(listed, "worktree", "add", "-q", str(base / "listed-branch"), "-b", "b")
    for place in (own, own / "src" / "deep", base / "own-branch", listed, base / "listed-branch"):
        assert crew_circle.circle_of(place) == 7, place
    keyless, nobodys = repo(base / "keyless"), repo(base / "nobodys", 8, crew=False)
    (base / "plain").mkdir()
    nowhere = (keyless, nobodys, base / "plain", base / "removed", "relative", "", None)
    for place in nowhere:
        assert crew_circle.circle_of(place) is None, place
    assert crew_lookup.checkout_of(base / "own-branch") == own.resolve()
    assert crew_lookup.checkout_of(base / "plain") == (base / "plain").resolve()


def test_a_crew_in_doubt_has_no_circle_to_tell(tmp_path, directory):
    """The role takes the crew that is found beside an unread one; the circle does not."""
    own, listed = (
        repo(tmp_path / "own", 7, repos=["acme/listed"]),
        repo(tmp_path / "listed", crew=False),
    )
    directory(own, tmp_path / "gone")
    assert crew_lookup.lookup(listed).kind == crew_lookup.FOUND
    with pytest.raises(crew_circle.CircleUnreadableError, match="gone"):
        crew_circle.circle_of(listed)
    assert crew_circle.circle_of(own) == 7


@pytest.mark.parametrize(
    "block",
    [{"circle_id": v} for v in ("7", 0, -3, True, 7.0, [7], {"id": 7}, None)] + ["7", None],
)
def test_a_circle_that_is_there_and_wrong_is_a_doubt(tmp_path, block):
    own = repo(tmp_path / "own")
    (own / ".weside" / "config.json").write_text(json.dumps({"weside": block}))
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(own)


def test_without_the_key_there_is_no_circle(tmp_path):
    own = repo(tmp_path / "own", with_config=False)
    assert crew_circle.circle_of(own) is None
    for doc in ({}, {"weside": {}}):
        config(own, **doc)
        assert crew_circle.circle_of(own) is None


def test_a_doubt_is_no_answer(tmp_path, directory):
    """A half-written config, a worktree whose repo is gone."""
    own = repo(tmp_path / "own", 7)
    directory(own)
    git(own, "worktree", "add", "-q", str(tmp_path / "tree"), "-b", "b")
    (own / ".weside" / "config.json").write_text('{"weside": {"circle_id": 7')
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(own)
    (own / ".git").rename(own / "gone")
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(tmp_path / "tree")


def test_a_worktree_without_a_main_checkout_behind_it(tmp_path, directory):
    """A submodule's or a bare repo's: with a crew file of its own nothing says whether its key is
    current; as a listed repo it has the crew by its origin."""
    source, top = repo(tmp_path / "source", 5), repo(tmp_path / "top", 7)
    git(source, "add", "-f", ".")
    git(source, "commit", "-qm", "c")
    git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "sub")
    git(top / "sub", "worktree", "add", "-q", str(tmp_path / "sub-tree"), "-b", "b")
    git(tmp_path, "clone", "-q", "--bare", str(source), str(tmp_path / "store.git"))
    git(tmp_path / "store.git", "worktree", "add", "-q", str(tmp_path / "bare-tree"), "-b", "b")
    git(tmp_path, "clone", "-q", "--bare", str(source), str(tmp_path / "hub" / ".git"))
    git(tmp_path / "hub" / ".git", "worktree", "add", "-q", str(tmp_path / "hub-tree"), "-b", "b")
    assert crew_circle.circle_of(top / "sub") == 5
    for tree in ("sub-tree", "bare-tree"):
        (tmp_path / tree / "deep").mkdir()
        for place in (tmp_path / tree, tmp_path / tree / "deep"):
            with pytest.raises(crew_circle.CircleUnreadableError):
                crew_circle.circle_of(place)
    assert crew_lookup.checkout_of(tmp_path / "hub-tree") == (tmp_path / "hub").resolve()
    main = repo(tmp_path / "main", 6, repos=["acme/top", "acme/source"])
    directory(main)
    (tmp_path / "bare-tree" / ".weside" / "crew.json").unlink()
    git(tmp_path / "store.git", "remote", "set-url", "origin", "https://github.com/acme/source")
    assert crew_circle.circle_of(tmp_path / "bare-tree") == 6


@pytest.mark.parametrize("named", ["../own/.git/worktrees/pruned", "../gone/.git/modules/x", ""])
def test_a_mark_that_leads_nowhere_is_a_doubt(tmp_path, directory, named):
    """A pruned worktree, a submodule whose repo moved: not the circle of what the path spells."""
    directory(repo(tmp_path / "own", 7))
    (tmp_path / "tree").mkdir()
    (tmp_path / "tree" / ".git").write_text(f"gitdir: {named}\n")
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(tmp_path / "tree")


def test_an_inherited_git_dir_decides_nothing(tmp_path, monkeypatch):
    """Set in every git hook."""
    own, plain = repo(tmp_path / "own", 7), tmp_path / "plain" / "deep"
    plain.mkdir(parents=True)
    git(own, "worktree", "add", "-q", str(tmp_path / "tree"), "-b", "b")
    monkeypatch.setenv("GIT_DIR", str(own / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(own))
    assert crew_circle.circle_of(plain) is None and crew_lookup.checkout_of(plain) == plain
    assert crew_circle.circle_of(tmp_path / "tree") == 7


def test_a_line_carries_on_within_one_circle(tmp_path):
    one, same = repo(tmp_path / "one", 7), repo(tmp_path / "same", 7)
    other, plain, bare = repo(tmp_path / "other", 8), tmp_path / "plain", tmp_path / "bare"
    plain.mkdir()
    bare.mkdir()
    gone = tmp_path / "gone"
    cases = {
        (one, same): True,
        (one, other): False,
        (one, plain): False,
        (plain, one): False,
        (plain, bare): True,
        (gone, one): False,
        (gone, plain): True,  # where no circle is named, nothing changes
        (None, one): False,
        (None, plain): True,
    }
    for (old, new), told in cases.items():
        assert crew_circle.carries(old and str(old), str(new)) is told, (old, new)
    (one / ".weside" / "config.json").write_text("{")
    assert crew_circle.carries(str(one), str(same)) is False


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
    git(tmp_path, "init", "-q")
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


def test_setup_does_not_ask_in_a_repo_a_main_repo_lists(tmp_path, directory):
    main = repo(tmp_path / "main", 7, repos=["acme/listed"])
    listed = repo(tmp_path / "listed", crew=False)
    directory(main)
    got = crew_circle.may_ask(listed)
    assert got["ask"] is False and str(main) in got["why"]
    directory(main, tmp_path / "gone")
    (main / ".weside" / "crew.json").write_text("{")
    got = crew_circle.may_ask(listed)
    assert got["ask"] is False and "cannot be told" in got["why"]


def test_a_worktree_answers_like_the_launcher(tmp_path):
    """`checkout_of` and `worker_launch.main_checkout` name one main checkout."""
    own = repo(tmp_path / "own", 7)
    assert crew_lookup.checkout_of(own) == worker_launch.main_checkout(own).resolve()
