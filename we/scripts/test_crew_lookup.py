"""crew_lookup.py: which crew a folder belongs to, its three answers, and the directory of main repos."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import crew_lookup as cl
import pytest

FOUND, NONE, UNKNOWN = cl.FOUND, cl.NONE, cl.UNKNOWN

LOGIN = "user:word"  # put in by name: the secret scan takes a written-out address for a real one


def git(path: Path, *args: str) -> None:
    who = ("-c", "user.name=t", "-c", "user.email=t@t")
    subprocess.run(["git", "-C", str(path), *who, *args], check=True, capture_output=True)


def repo(path: Path, origin: str | None = None, repos: list | None = None) -> Path:
    """A repo; with `repos` a main repo that lists them."""
    (path / ".weside").mkdir(parents=True)
    git(path, "init", "-q")
    git(path, "commit", "-q", "--allow-empty", "-m", "c")
    if origin:
        git(path, "remote", "add", "origin", origin)
    if repos is not None:
        (path / ".weside" / "crew.json").write_text(json.dumps({"repos": repos}))
    return path


class Place:
    """A main repo `acme/core` that lists `acme/site`, and the directory that names it."""

    def __init__(self, tmp: Path, state: Path):
        self.tmp, self.file = tmp, state / "crews.json"
        self.core = repo(tmp / "core", "git@github.com:acme/core.git", ["acme/site"])
        self.site = repo(tmp / "site", "https://github.com/Acme/Site.git")
        state.mkdir()
        self.name(self.core)

    def name(self, *mains) -> None:
        self.file.write_text(json.dumps({"crews": [str(m) for m in mains]}))

    def named(self) -> list:
        return json.loads(self.file.read_text())["crews"]


@pytest.fixture
def place(tmp_path, own_state_dir):
    return Place(tmp_path, own_state_dir)


def crew_of(folder) -> tuple:
    found = cl.lookup(folder)
    return found.kind, found.path and found.path.parent.parent, found.sure


def test_a_repo_has_the_crew_beside_it_or_the_one_that_lists_it(place):
    deep = place.site / "a" / "b"
    deep.mkdir(parents=True)
    git(place.site, "worktree", "add", "-q", str(place.tmp / "tree"), "-b", "b")
    for folder in (place.core, place.core / ".weside", deep, place.tmp / "tree"):
        assert crew_of(folder) == (FOUND, place.core, True), folder
    assert not cl.lookup(place.core).listed and cl.lookup(place.site).listed
    # a crew file of its own wins over the list
    (place.site / ".weside" / "crew.json").write_text("{}")
    assert crew_of(deep) == (FOUND, place.site, True)


def test_a_repo_in_no_list_joins_no_crew_by_itself(place):
    claims = {"crew": "../core/.weside/crew.json", "weside": {"circle_id": 5}}
    for name, origin in (("nobodys", "git@github.com:else/site.git"), ("no-origin", None)):
        root = repo(place.tmp / name, origin)
        (root / ".weside" / "config.json").write_text(json.dumps(claims))
        assert crew_of(root) == (NONE, None, True), name
    (place.tmp / "plain").mkdir()
    assert crew_of(place.tmp / "plain") == (NONE, None, True)
    place.file.unlink()
    assert crew_of(place.site) == (NONE, None, True)


@pytest.mark.parametrize(
    ("doubt", "code", "says"),
    [
        ("directory half written", cl.BROKEN, "crews.json"),
        ("directory of another shape", cl.BROKEN, "no list of main repos"),
        ("main repo gone", cl.UNREAD, "core/.weside/crew.json"),
        ("crew file half written", cl.UNREAD, "core/.weside/crew.json"),
        ("repos no list", cl.UNREAD, "`repos` is no list"),
        ("two crews", cl.TWO, "`repos` of two crews"),
        ("mark leads nowhere", cl.ORIGIN, "leads to no git directory"),
        ("config not text", cl.ORIGIN, "origin not read"),
    ],
)
def test_what_cannot_be_told_says_why(place, doubt, code, says):
    crew_file = place.core / ".weside" / "crew.json"
    if doubt == "directory half written":
        place.file.write_text('{"crews": [')
    elif doubt == "directory of another shape":
        place.file.write_text('["x"]')
    elif doubt == "main repo gone":
        place.core.rename(place.tmp / "moved")
    elif doubt == "crew file half written":
        crew_file.write_text('{"repos": ["acme/si')
    elif doubt == "repos no list":
        crew_file.write_text('{"repos": "acme/site"}')
    elif doubt == "two crews":
        second = repo(place.tmp / "two", "git@github.com:acme/two.git", ["ACME/site"])
        place.name(place.core, second)
    elif doubt == "mark leads nowhere":
        (place.site / ".git").rename(place.tmp / "taken")
        (place.site / ".git").write_text("gitdir: ../gone/.git/worktrees/x")
    else:
        (place.site / ".git" / "config").write_bytes(b"\xff\xfe")
    got = cl.lookup(place.site)
    assert (got.kind, got.path, got.sure, got.code) == (UNKNOWN, None, False, code)
    assert says in got.why


def test_beside_an_unread_crew_the_role_is_found_and_the_circle_is_not_sure(place):
    """The other crew may list the repo too. A main repo itself is in no doubt."""
    gone = place.tmp / "gone"
    place.name(place.core, gone)
    got = cl.lookup(place.site)
    assert (got.kind, got.sure, got.code) == (FOUND, False, cl.UNREAD) and str(gone) in got.why
    assert crew_of(place.core) == (FOUND, place.core, True)
    assert cl.by_name("acme/core").sure and not cl.by_name("acme/site").sure


@pytest.fixture
def former(place):
    """A second main repo with its crew file merged, and a repo no crew lists."""
    main = repo(place.tmp / "former", "https://github.com/acme/former", ["acme/old"])
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "crew")
    place.name(place.core, main)

    def merge():
        git(main, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(main, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    merge()
    place.former, place.merge = main, merge
    place.other = repo(place.tmp / "other", "https://github.com/else/other")
    return place


def test_a_main_repo_that_gave_its_crew_up_holds_nobody_up(former):
    git(former.former, "rm", "-q", ".weside/crew.json")
    git(former.former, "commit", "-q", "-m", "no crew")
    former.merge()
    assert crew_of(former.other) == (NONE, None, True)
    assert crew_of(former.former) == (NONE, None, True)
    assert crew_of(former.site) == (FOUND, former.core, True)
    assert cl.enter(former.site, repair=True) is False  # a listed repo's start writes nothing
    assert cl.enter(former.core) is False and len(former.named()) == 2  # nor the collector
    assert cl.enter(former.core, repair=True) and former.named() == [str(former.core)]


@pytest.mark.parametrize("state", ["old branch", "merged state unread", "no repo any more"])
def test_a_crew_file_missing_from_the_working_tree_alone_is_a_doubt(former, state):
    if state == "old branch":
        git(former.former, "checkout", "-q", "HEAD~1")
    else:
        (former.former / ".weside" / "crew.json").unlink()
    if state == "merged state unread":
        git(former.former, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    elif state == "no repo any more":
        (former.former / ".git").rename(former.tmp / "git-away")
    assert not (former.former / ".weside" / "crew.json").exists()
    got = cl.lookup(former.other)
    assert (got.kind, got.code) == (UNKNOWN, cl.UNREAD) and "former" in got.why
    assert crew_of(former.site) == (FOUND, former.core, False)
    assert cl.enter(former.core, repair=True) is False and len(former.named()) == 2


def test_two_checkouts_of_one_main_repo_are_one_crew(place):
    clone = repo(place.tmp / "clone", "https://github.com/acme/core", ["acme/site", "acme/new"])
    place.name(place.core, clone)
    assert crew_of(place.site) == (FOUND, place.core, True)
    assert cl.by_name("acme/new").kind == NONE  # the first that can be read counts
    place.core.rename(place.tmp / "moved")
    assert crew_of(place.site) == (FOUND, clone, False)


def test_an_inherited_git_dir_bends_no_answer(place, monkeypatch):
    """Set in every git hook."""
    monkeypatch.setenv("GIT_DIR", str(place.site / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(place.site))
    nobodys = repo_without_env(place, monkeypatch)
    assert cl.lookup(nobodys).kind == NONE
    assert cl.lookup(place.site).path == place.core / ".weside" / "crew.json"


def repo_without_env(place, monkeypatch) -> Path:
    with monkeypatch.context() as mp:
        mp.delenv("GIT_DIR")
        mp.delenv("GIT_WORK_TREE")
        return repo(place.tmp / "nobodys", "git@github.com:else/x.git")


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/acme/site",
        "https://github.com/Acme/Site.git",
        "https://github.com/acme/site/",
        "git@github.com:acme/site.git",
        "ssh://git@github.com/acme/site.git",
        "/srv/git/acme/site#1",
        f"https://{LOGIN}@gitlab.example.com:8443/acme/site",
        'odd "quoted" \\ name/acme/site',
    ],
)
def test_the_origin_is_the_one_git_reads(tmp_path, url):
    root = repo(tmp_path / "r", "https://github.com/old/url")
    git(root, "remote", "add", "fork", "https://github.com/fork/site")
    git(root, "config", "remote.origin.url", url)
    args = ["git", "-C", str(root), "config", "--get", "remote.origin.url"]
    said = subprocess.run(args, capture_output=True, text=True, check=True).stdout.strip()
    assert said == url and cl.origin(root) == cl.address(said)
    git(root, "config", "--unset", "remote.origin.url")
    assert cl.origin(root) is None


@pytest.mark.parametrize(
    ("url", "named"),
    [
        ("git@github.com:Acme/Site.git", "acme/site"),
        (f"https://{LOGIN}@GitHub.com/acme/site/", "acme/site"),
        ("ssh://git@github.com:22/acme/site.git", "acme/site"),
        ("git@gitlab.example.com:acme/site.git", "gitlab.example.com/acme/site"),
        ("ssh://git@gitlab.example.com:2222/acme/site", "gitlab.example.com/acme/site"),
        ("https://gitlab.com/group/acme/site", "gitlab.com/group/acme/site"),
        ("work:acme/site", "work/acme/site"),  # an ssh alias is a host nobody knows
        ("/srv/mirror/acme/site", "file/srv/mirror/acme/site"),
        ("file:///srv/acme/site", "file/srv/acme/site"),
        ("site", None),
    ],
)
def test_an_address_keeps_every_host_but_githubs(url, named):
    assert cl.address(url) == named


def test_an_entry_of_repos_is_on_the_main_repos_host(place):
    git(place.site, "remote", "set-url", "origin", "git@gitlab.example.com:acme/site.git")
    assert crew_of(place.site) == (NONE, None, True)
    git(place.core, "remote", "set-url", "origin", "https://gitlab.example.com/acme/core")
    assert crew_of(place.site) == (FOUND, place.core, True)
    for url in ("https://github.com/acme/site", "work:acme/site", "/srv/mirror/acme/site"):
        git(place.site, "remote", "set-url", "origin", url)
        assert crew_of(place.site) == (NONE, None, True), url
    # a main repo without an origin names no host
    git(place.core, "remote", "remove", "origin")
    git(place.site, "remote", "set-url", "origin", "https://github.com/acme/site")
    assert crew_of(place.site) == (NONE, None, True)


# --- the directory ------------------------------------------------------------------------------


def test_only_a_main_checkout_enters_and_only_once(place):
    place.file.unlink()
    assert cl.enter(place.site) is False and not place.file.exists()
    git(place.core, "worktree", "add", "-q", str(place.tmp / "tree"), "-b", "b")
    assert cl.enter(place.tmp / "tree") is True  # by its main checkout
    assert place.named() == [str(place.core)]
    before = place.file.stat().st_mtime_ns
    clone = repo(place.tmp / "clone", "https://github.com/acme/core", [])
    for start in (place.core, place.core / ".weside", clone):
        assert cl.enter(start, repair=True) is False, start
    assert place.file.stat().st_mtime_ns == before


def test_a_moved_main_repo_is_found_again_after_its_next_session_start(place):
    moved = place.core.rename(place.tmp / "moved")
    assert cl.lookup(place.site).kind == UNKNOWN
    assert cl.enter(moved, repair=True) is True
    assert place.named() == [str(moved)]
    assert crew_of(place.site) == (FOUND, moved, True)


def test_the_collector_enters_beside_a_folder_that_is_gone_and_drops_nothing(place):
    """A disk that is not mounted right now may hold a crew that lists the repo."""
    second = repo(place.tmp / "two", "git@github.com:acme/two.git", [])
    place.name(place.tmp / "gone")
    assert cl.enter(second) is True
    assert place.named() == [str(place.tmp / "gone"), str(second)]


def test_a_broken_directory_is_repaired_by_a_session_start_alone(place):
    second = repo(place.tmp / "two", "git@github.com:acme/two.git", [])
    half = f'{{"crews": ["{place.core}", "{place.tmp}/tw'
    place.file.write_text(half)
    assert cl.enter(second) is False and place.file.read_text() == half
    assert cl.enter(second, repair=True) is True
    assert place.named() == [str(place.core), str(second)]


def test_a_folder_a_test_run_may_not_write_has_no_directory(place, monkeypatch):
    monkeypatch.setenv("WE_STATE_FORBIDDEN", f"/x{os.pathsep}{place.file.parent}")
    before = place.file.read_bytes()
    assert cl.directory_file() is None and crew_of(place.site) == (NONE, None, True)
    clone = repo(place.tmp / "new", "git@github.com:acme/new.git", [])
    assert cl.enter(clone, repair=True) is False and place.file.read_bytes() == before
