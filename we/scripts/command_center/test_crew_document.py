"""crew_document.py: what leaves the machine, for which circle, and how honest it is about time.

A crew of two repos (the main one with the crew file and circle 5, a listed one), a repo of another
crew that names circle 5 too, and a folder that is no repo, on a machine of its own (`HOME`, state
directory, cache)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import crew_answers  # noqa: E402
import crew_circle  # noqa: E402
import crew_document as cd  # noqa: E402
from test_accounts import PAYLOAD, fake_cswap  # noqa: E402
from test_open_ends import UNTIL, at, ctx, jsonl, pr  # noqa: E402

CREW = {
    "version": 2,
    "roles": {"coordinator": "ada", "architecture": "bo"},
    "members": {"ada": {"name": "Ada"}, "bo": {"name": "Bo", "workplace": "../site"}},
    "repos": ["acme/site"],
    "flow": {"board_jql": "parked"},
    "board": {
        "work_item_url": "https://tickets.example.org/browse/{key}",
        "change_word": "PR",
        "states": {"on_hold": "ON_HOLD"},
    },
}
SECRET_TITLE = "the login takes any password"
TOKEN = "ghp_" + "a1B2" * 9


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


def repo(path: Path, circle=None, origin=None, crew=None) -> Path:
    (path / ".weside").mkdir(parents=True)
    git(path, "init", "-q")
    if origin:
        git(path, "remote", "add", "origin", f"https://github.com/{origin}.git")
    name(path, circle)
    if crew:
        (path / ".weside" / "crew.json").write_text(json.dumps(crew))
    return path


def name(path: Path, circle) -> None:
    doc = {} if circle is None else {"weside": {"circle_id": circle}}
    (path / ".weside" / "config.json").write_text(json.dumps(doc))


class World:
    def __init__(self, tmp: Path):
        self.home, self.state, self.cache = tmp / "home", tmp / "state", tmp / "cache"
        self.app = repo(tmp / "app", 5, "acme/app", CREW)
        self.site = repo(tmp / "site", None, "acme/site")
        other = {
            "version": 2,
            "roles": {"coordinator": "zed"},
            "members": {"zed": {"name": "Zed"}},
        }
        self.other = repo(tmp / "other", 5, "umbrella/lab", other)
        self.plain = tmp / "plain"
        for folder in (self.home, self.state, self.cache, self.plain):
            folder.mkdir()
        self.crews(self.app)
        self.agents: list = []
        self.lines: list = []
        self.queue: list = []
        self.stories: dict = {}
        self.parked: dict = {}
        self.taken = 5
        self.github: list = [self.repo_doc("acme/app"), self.repo_doc("acme/site")]
        self.main = None

    def crews(self, *mains) -> None:
        """The directory of main repos as their session starts leave it."""
        doc = {"crews": [str(m) for m in mains]}
        (self.state / "crews.json").write_text(json.dumps(doc))

    def list_repos(self, main, *repos) -> None:
        file = main / ".weside" / "crew.json"
        file.write_text(json.dumps({**json.loads(file.read_text()), "repos": list(repos)}))

    def session(self, who, cwd, line=None, **row):
        sid = f"sid-{who}"
        self.agents.append(
            {
                "name": who,
                "sessionId": sid,
                "pid": 10_000_000 + len(self.agents),
                "kind": "interactive",
                "status": "busy",
                "startedAt": (UNTIL - timedelta(hours=4)).timestamp() * 1000,
                "cwd": str(cwd),
                **row,
            }
        )
        if line is not None:
            self.lines.append({"name": who, "session_id": sid, "cwd": str(cwd)})
            self.lines[-1].update(updated_at=at(180), **line)
        return sid

    def ask(self, qid, minutes=30, item=None, **line):
        """A posted question, open while `item` is not False."""
        row = {"id": qid, "ts": at(minutes), "session": "Ada", "key": "ABC-1", "cause": "info"}
        row.update(ask=f"ask {qid}", recommendation="yes", key_title=f"title {qid}")
        row.update(line)
        if item is not False:
            self.queue.append({k: v for k, v in row.items() if k not in ("uid", "checkout")})
        with (self.state / "board-questions.jsonl").open("a") as fh:
            fh.write(json.dumps({**row, "outcome": "posted"}) + "\n")

    @staticmethod
    def repo_doc(slug, *prs, minutes=1):
        doc = {"repo": slug, "prs": {p["number"]: p for p in prs}, "required": {"main": ["test"]}}
        return {**doc, "default": {}, "fetched_at": at(minutes)}

    def lay(self) -> None:
        """The board, the snapshot and the cache as their writers leave them."""
        board = {"sessions": self.lines, "owner_queue": self.queue}
        (self.state / "board.json").write_text(json.dumps(board))
        snap = {"schema_version": 2, "@taken": at(self.taken), "stories": self.stories}
        snap.update(epics={}, board=self.parked)
        (self.state / "board-tickets.json").write_text(json.dumps(snap))
        project = cd.fi.resolve_project(
            self.state / "board.json", self.app / ".weside" / "crew.json"
        )
        cd.zentrale._slow_path(self.cache, project).write_text(
            json.dumps({"github": self.github, "main": self.main})
        )

    @property
    def folder(self) -> Path:
        return self.state / "crew"

    def write(self, minutes=0, cwd=None, lay=True) -> dict:
        """One run `minutes` after UNTIL: `{circle: document}`."""
        if lay:
            self.lay()
        files = cd.write(
            self.folder,
            cwd or self.app,
            UNTIL + timedelta(minutes=minutes),
            cd.Log(),
            agents=[dict(a) for a in self.agents],
            cache=self.cache,
        )
        return {int(f.stem): json.loads(f.read_text()) for f in files}


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path)
    monkeypatch.setenv("HOME", str(w.home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(w.home / ".claude"))
    monkeypatch.setenv("WE_STATE_DIR", str(w.state))
    monkeypatch.setattr(cd.worker_supervisor.wl, "_pid_lives", lambda pid: int(pid) > 0)
    return w


def entry(key, entry_id, machine, **more) -> dict:
    """An answer of weside as the carrier lays it down."""
    out = {"document_id": machine, "moved_at": None, "entry_id": entry_id, "kind": "answer"}
    out.update(target={"kind": "question", "key": key}, text=None, author={"role": "creator"})
    out.update(created_at=at(20), expires_at=None, answer="accept", answered_from="app")
    return {**out, "client_answer_id": "c-1", **more}


def items(doc, kind) -> dict:
    return {i["key"]: i for i in doc["items"] if i["kind"] == kind}


def names(doc) -> set:
    return {i["facts"]["name"] for i in items(doc, "session").values()}


def story(title="a title", status="In Progress", security=False, **more) -> dict:
    return {"status": status, "summary": title, "labels": ["Security"] * security, **more}


# --- by circle: AC 2, 3, 26 ----------------------------------------------------------------------


def test_a_session_is_in_the_document_of_its_circle_and_in_no_other(world):
    """AC 3: another crew's session, one without a circle; not by name, not in a line naming it."""
    world.session("Ada", world.app, {"now": "sorts the board", "waiting_on": "human"})
    world.session("site-build", world.site, {"now": "builds"})
    world.session("lab-master", world.other, {"now": "secret lab", "waiting_on": "coordinator"})
    world.session("wanderer", world.plain, {"now": "looks around", "waiting_on": "coordinator"})
    world.ask("Q1", session="lab-master", asker_id="sid-lab-master")
    docs = world.write()
    assert set(docs) == {5} and names(docs[5]) == {"Ada", "site-build"}
    text = json.dumps(docs)
    for hidden in ("lab-master", "secret lab", "wanderer", "looks around", "umbrella"):
        assert hidden not in text, hidden
    assert docs[5]["without_circle"] == 1  # another crew's session is not one of ours


def test_only_the_main_repo_names_the_circle(world):
    """A worktree whose branch has no key yet, a listed repo that names another circle, a repo in no
    list that names this one."""
    name(world.site, 6)
    git(
        world.app,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-qm",
        "c",
        "--allow-empty",
    )
    git(world.app, "worktree", "add", "-q", str(world.app.parent / "app-branch"), "-b", "b")
    lone = repo(world.app.parent / "lone", 5)
    for who, cwd in (("a", world.app.parent / "app-branch"), ("b", world.site), ("c", lone)):
        world.session(who, cwd)
    docs = world.write()
    assert list(docs) == [5] and names(docs[5]) == {"a", "b"}


def test_questions_and_state_texts_stay_in_the_circle_they_were_written_in(world):
    """AC 26: also after their sessions ended; without a place the question is the home circle's,
    the text nobody's."""
    texts = world.state / "member-state"
    texts.mkdir()
    checkouts = {"Q1": world.app, "Q2": world.site, "Q3": world.plain, "Q4": world.other}
    for qid, place in checkouts.items():
        world.ask(qid, uid=f"uid-{qid}", checkout=str(place))
    world.ask("Q5")  # asked before the log said where

    def write_text(member, **place):
        doc = {"text": f"text {member}", "written_at": at(9), "session_id": "gone", **place}
        (texts / f"{member}.json").write_text(json.dumps(doc))

    write_text("ada", checkout=str(world.site))
    write_text("bo")
    docs = world.write()
    asked = {q["facts"]["question_id"] for q in items(docs[5], "question").values()}
    ends = {i["facts"]["item"] for i in items(docs[5], "open_end").values()}
    assert list(docs) == [5] and asked == ends == {"Q1", "Q2", "Q5"}
    [text] = items(docs[5], "member_state").values()
    assert text["key"] == "ada" and text["written_at"] == at(9)
    assert text["facts"] == {"name": "Ada", "written_by": "gone"}
    write_text("ada", checkout=str(world.other))  # another crew's member of the same key
    assert not items(world.write(1)[5], "member_state")


def test_a_main_repo_nobody_can_read_leaves_the_documents_as_they_are(world):
    world.session("site-build", world.site)
    world.write()
    before = (world.folder / "5.json").read_bytes()
    (world.app / ".weside" / "config.json").write_text("{")
    with pytest.raises(cd.DocumentError):
        world.write(2)
    assert (world.folder / "5.json").read_bytes() == before


# --- one rule for every repo: whose work leaves, and for which circle ------------------------------


def work_in(world, place, slug=None, who="visitor") -> None:
    """A session, a question, a state text and a pull request of the repo at `place`."""
    world.session(who, place, {"now": f"works as {who}", "waiting_on": "human"})
    world.ask(f"Q{len(world.agents)}", uid=f"uid-{who}", session=who, checkout=str(place))
    if slug:
        world.github.append(world.repo_doc(slug, pr(7, [ctx("test")], title=f"change of {who}")))


def left(docs, who="visitor") -> bool:
    """Whether anything of `who`'s work is in any document."""
    text = json.dumps(docs)
    return any(x in text for x in (who, f"uid-{who}"))


def test_the_work_of_a_listed_repo_is_in_the_crews_document(world):
    """A session, a helper session, a question with its text, a pull request, an open end; from a
    checkout, a worktree of it, and a listed repo that is a submodule."""
    ident = ("-c", "user.name=t", "-c", "user.email=t@t")
    git(world.site, *ident, "commit", "-qm", "c", "--allow-empty")
    git(world.site, "worktree", "add", "-q", str(world.app.parent / "site-branch"), "-b", "b")
    source = repo(world.app.parent / "source")
    git(source, *ident, "commit", "-qm", "c", "--allow-empty")
    allow = ("-c", "protocol.file.allow=always")
    git(world.app, *allow, "submodule", "add", "-q", str(source), "part")
    git(world.app / "part", "remote", "set-url", "origin", "git@github.com:Acme/Part.git")
    git(world.app / "part", "worktree", "add", "-q", str(world.app.parent / "part-b"), "-b", "b")
    world.list_repos(world.app, "acme/site", "acme/part")
    world.github = []
    places = {
        "site-master": world.site,
        "ABC-1-build": world.app.parent / "site-branch",
        "part-master": world.app / "part",
        "ABC-2-build": world.app.parent / "part-b",
    }
    for who, place in places.items():
        work_in(world, place, who=who)
    world.github = [
        world.repo_doc("acme/site", pr(7, [ctx("test")])),
        world.repo_doc("acme/part", pr(8, [ctx("test")])),
    ]
    docs = world.write()
    assert list(docs) == [5] and names(docs[5]) == set(places)
    asked = items(docs[5], "question")
    assert set(asked) == {f"uid-{who}" for who in places}
    assert asked["uid-site-master"]["text"]["ask"] == "ask Q1"
    assert set(items(docs[5], "change_request")) == {"acme/site#7", "acme/part#8"}
    ends = {i["facts"]["item"] for i in items(docs[5], "open_end").values()}
    assert {"Q1", "Q2", "Q3", "Q4", "acme/site#7"} <= ends
    assert docs[5]["without_circle"] == 0


@pytest.mark.parametrize(
    "case", ["another crew", "another crew's", "no crew", "no repo", "no origin", "two crews"]
)
def test_a_repo_that_is_not_the_crews_alone_sends_nothing(world, capsys, case):
    """Whatever circle or crew file a repo names for itself: only the main repo's list counts."""
    place, slug = world.app.parent / "guest-repo", "acme/guest"
    if case == "another crew":
        place, slug = world.other, "umbrella/lab"
    elif case == "no repo":
        place, slug = world.plain, None
    else:
        repo(place, 5, None if case == "no origin" else slug)
        doc = {"crew": "../app/.weside/crew.json", "weside": {"circle_id": 5}}
        (place / ".weside" / "config.json").write_text(json.dumps(doc))
    if case in ("another crew's", "two crews"):
        world.list_repos(world.other, slug)
    if case in ("no origin", "two crews"):
        world.list_repos(world.app, "acme/site", slug)
    if case == "no origin":
        slug = None
    world.crews(world.app, world.other)
    work_in(world, place, slug)
    docs = world.write()
    assert not left(docs) and set(docs) == {5}
    said = [x for x in capsys.readouterr().err.splitlines() if "two crews" in x]
    assert len(said) == (case == "two crews"), said


DOUBTS = [
    "half a directory",
    "no list",
    "moved",
    "half a crew file",
    "gone crew file",
    "two crews",
]


@pytest.mark.parametrize("doubt", DOUBTS)
def test_what_cannot_be_told_keeps_what_was_sent_and_sends_nothing_new(world, doubt):
    """While one entry of the directory cannot be read, another crew may name the repo too: its
    main repo still tells the role, nobody tells the circle. The main repo itself is not in doubt."""
    world.crews(world.app, world.other)
    work_in(world, world.site, who="before")
    world.github = [world.repo_doc("acme/app"), world.repo_doc("acme/site", pr(6, [ctx("test")]))]
    before = world.write()
    assert left(before, "before") and "acme/site#6" in items(before[5], "change_request")
    if doubt == "half a directory":
        (world.state / "crews.json").write_text('{"crews": ["/')
    elif doubt == "no list":
        (world.state / "crews.json").write_text('{"crews": 3}')
    elif doubt == "moved":
        world.other.rename(world.other.with_name("moved"))
    elif doubt == "half a crew file":
        (world.other / ".weside" / "crew.json").write_text('{"version": 2, "rep')
    elif doubt == "gone crew file":
        (world.other / ".weside" / "crew.json").unlink()
    else:
        world.list_repos(world.other, "Acme/Site")
    work_in(world, world.site)
    world.github[1] = world.repo_doc(
        "acme/site", pr(6, [ctx("test")]), pr(7, [ctx("test")], title="change of visitor")
    )
    work_in(world, world.app, who="at-home")
    docs = world.write(1)
    assert list(docs) == [5] and left(docs, "at-home") and not left(docs)
    for kind in ("session", "question", "change_request"):
        kept = items(before[5], kind)
        assert kept and {k: items(docs[5], kind)[k]["text"] for k in kept} == {
            k: i["text"] for k, i in kept.items()
        }, kind
    assert docs[5]["sources"]["github acme/site"]["read"] is False


@pytest.mark.parametrize("doubt", ["two crews", "gone"])
def test_a_question_in_doubt_closes_without_words(world, doubt):
    """Its owner answered it; the place it was asked in is gone, or two crews claim it."""
    place = {"checkout": str(world.site), "uid": "u1"}
    world.session("Ada", world.site)
    world.ask("Q1", ask="Which?", **place)
    before = world.write()[5]
    if doubt == "gone":
        world.site.rename(world.site.with_name("moved"))
    else:
        world.crews(world.app, world.other)
        world.list_repos(world.other, "acme/site")
    world.queue[0].update(ask="new words", key_title="new words")
    world.ask("Q2", ask="new words", checkout=str(world.site), uid="u2")
    doc = world.write(1)[5]
    for kind in ("question", "open_end"):
        assert items(before, kind) and items(doc, kind) == items(before, kind), kind
    world.queue.clear()
    row = {"id": "Q1", "answer": "accept", "ts": at(3), "session": "pane"}
    jsonl(world.state / "board-answers.jsonl", [{**row, "quote": "new words"}])
    doc = world.write(2)[5]
    assert "new words" not in json.dumps(doc) and not items(doc, "open_end")
    [old], [q] = items(before, "question").values(), items(doc, "question").values()
    told = {"state": "answered", "closed_at": at(3), "answer": "accept"}
    told.update(answered_at=at(3), answered_via="board")
    assert q["facts"] == {**old["facts"], **told} and q["text"] == old["text"]
    world.site.with_name("moved").rename(world.site) if doubt == "gone" else world.crews(world.app)
    assert items(world.write(3)[5], "question")["u1"]["text"]["answer_text"] == "new words"


@pytest.mark.parametrize("what", ["a listed repo", "a main repo"])
def test_the_same_name_on_another_host_is_another_repo(world, what):
    """A client's `acme/site`; another crew whose main repo is called like ours."""
    if what == "a listed repo":
        place = repo(world.app.parent / "client", None)
        git(place, "remote", "add", "origin", "git@gitlab.example.com:acme/site.git")
    else:
        place = world.other
        git(place, "remote", "set-url", "origin", "https://gitlab.example.com/acme/app.git")
    work_in(world, place)
    work_in(world, world.site, who="at-site")
    docs = world.write()
    assert list(docs) == [5] and left(docs, "at-site") and not left(docs)


def test_a_directory_that_is_missing_means_no_crew_for_a_listed_repo(world):
    (world.state / "crews.json").unlink()
    work_in(world, world.site)
    work_in(world, world.app, who="at-home")
    docs = world.write()
    assert left(docs, "at-home") and not left(docs)


def test_a_clone_in_another_folder_does_not_take_the_crew_over(world):
    """Of two checkouts of one main repo the first counts; a session in the clone is the crew's."""
    clone = repo(world.app.parent / "clone", 9, "acme/app", {**CREW, "repos": ["acme/guest"]})
    guest = repo(world.app.parent / "guest-repo", None, "acme/guest")
    world.crews(world.app, clone)
    work_in(world, guest)
    work_in(world, world.site, who="site-master")
    world.session("in-the-clone", clone)
    docs = world.write()
    assert list(docs) == [5] and not left(docs)
    assert names(docs[5]) == {"site-master", "in-the-clone"}


def test_a_listed_repo_keeps_a_security_title_and_a_secret_here(world):
    labelled = pr(7, [ctx("test")], title=SECRET_TITLE)
    labelled["labels"] = {"nodes": [{"name": "security"}]}
    world.stories = {"ABC-1": story(SECRET_TITLE, security=True)}
    world.github[1] = world.repo_doc("acme/site", labelled)
    place = {"checkout": str(world.site), "uid": "u1"}
    world.ask("Q1", ask=f"use {TOKEN}?", key_title=SECRET_TITLE, **place)
    world.session("site-master", world.site, {"now": f"tries {TOKEN}"})
    docs = world.write()
    raw = json.dumps(docs)
    assert SECRET_TITLE not in raw and TOKEN not in raw
    assert items(docs[5], "question")["u1"]["text"]["ask"] == "use [REDACTED]?"
    assert items(docs[5], "change_request")["acme/site#7"]["facts"]["title_withheld"] is True


# --- by field: AC 4, 5, 28 -----------------------------------------------------------------------


def titles(world, docs) -> str:
    """Every title field of every document."""
    found = []
    for doc in docs.values():
        for i in doc["items"]:
            found += [i["text"].get(f) for f in cd.TITLES.get(i["kind"], ())]
    return json.dumps(found)


@pytest.mark.parametrize("security", [True, None])
def test_a_security_title_is_in_no_title_field(world, security):
    """AC 4: the ticket's label, or labels nobody knows; a PR by its ticket and by its own label."""
    record = story(SECRET_TITLE, "ON_HOLD", bool(security), owners=["owner-ada"])
    if security is None:
        del record["labels"]
    world.parked = {"ABC-1": record}
    world.stories = {"ABC-2": story("plain title")}
    jsonl(
        world.state / "board-transitions.jsonl",
        [
            {"key": "ABC-1", "to": "in_progress", "ts": at(99), "title": SECRET_TITLE},
            {"key": "ABC-2", "to": "in_progress", "ts": at(99), "title": "plain title"},
        ],
    )
    labelled = pr(2, [ctx("test")], title=f"fix(ABC-2): {SECRET_TITLE}")
    labelled["labels"] = {"nodes": [{"name": "security"}]} if security else None
    world.github = [
        world.repo_doc(
            "acme/app", pr(1, [ctx("test")], title=f"fix(ABC-1): {SECRET_TITLE}"), labelled
        ),
        world.repo_doc("acme/site"),
    ]
    question = {"key_title": SECRET_TITLE, "ask": "merge ABC-1?", "checkout": str(world.app)}
    world.ask("Q1", uid="u1", key="ABC-1", **question)
    world.ask("Q2", uid="u2", key="ABC-2", pr_url="https://github.com/acme/app/pull/2", **question)
    world.ask("Q3", uid="u3", key="ABC-2", checkout=str(world.app), key_title="plain title")
    world.ask("Q4", uid="u4", key="some-plan", checkout=str(world.app), key_title="a plan")
    docs = world.write()
    assert SECRET_TITLE not in titles(world, docs)
    item = items(docs[5], "work_item")["ABC-1"]
    assert (item["facts"]["state"], item["facts"]["owners"]) == ("on_hold", ["ada"])
    changes = items(docs[5], "change_request")
    assert {k: c["facts"]["title_withheld"] for k, c in changes.items()} == {
        "acme/app#1": True,
        "acme/app#2": True,
    }
    asked = {q["facts"]["question_id"]: q for q in items(docs[5], "question").values()}
    held = {k: (q["facts"]["title_withheld"], q["text"]["key_title"]) for k, q in asked.items()}
    assert held == {
        "Q1": (True, None),
        "Q2": (True, None),
        "Q3": (False, "plain title"),
        "Q4": (False, "a plan"),
    }
    assert asked["Q1"]["text"]["ask"] == "merge ABC-1?"  # its own text is the owner's to read
    ends = items(docs[5], "open_end")
    assert ends["waiting:work_item:ABC-1"]["facts"]["title_withheld"] is True
    assert ends["waiting:work_item:ABC-2"]["text"]["title"] == "plain title"


def test_what_wakes_a_parked_story_goes_with_its_title(world):
    """AC 4, 17: `reopen` of the last move while the story is still parked."""
    world.parked = {
        "ABC-1": story(status="ON_HOLD"),
        "ABC-2": story(status="ON_HOLD", security=True),
        "ABC-3": story(status="ON_HOLD"),
        "ABC-4": story(status="Done"),
    }
    moved = {"to": "on_hold", "ts": at(50), "reopen": "x" * 300}
    rows = [{"key": k, **moved} for k in ("ABC-1", "ABC-2", "ABC-4")]
    jsonl(world.state / "board-transitions.jsonl", rows)
    got = items(world.write()[5], "work_item")
    assert {k: i["text"]["wakes_on"] for k, i in got.items()} == {
        "ABC-1": "x" * 200,
        "ABC-2": None,
        "ABC-3": None,  # not known; never "nothing"
        "ABC-4": None,
    }
    assert got["ABC-4"]["facts"]["state"] == "done"
    assert not items(world.write()[5], "open_end")  # the terminal's own lists show none of them


CONTRACT = {
    "brief": "topic member line_no written_from | line",
    "session": "name role member crew_role is_companion state activity keys waiting_on blocked_kind"
    " since said_at started_by | doing",
    "member_state": "name written_by | state_text",
    "work_item": "state epic is_epic owners components priority title_withheld | title wakes_on",
    "change_request": "keys checks checks_since url title_withheld | title",
    "open_end": "section end_kind item holder for since red title_withheld | title",
    "question": "question_id session session_name key cause question_kind urgent one_way change_url"
    " head state asked_at closed_at title_withheld answer answered_at answered_via delivered_to"
    " delivered_as delivered_at"
    " | ask recommendation key_title skipped_finding skipped_finding_reason answer_text",
}


def test_only_the_contracts_fields_leave(world):
    """AC 5: a copy of the contract's list; a new field needs both places. A key is redacted, a
    path and an address of the machine have no field at all."""
    assert set(cd.FACTS) == set(cd.TEXT) == set(CONTRACT)
    world.session("Ada", world.app, {"now": f"tries {TOKEN}", "topic": "t"}, model="m-1")
    world.ask("Q1", ask=f"use {TOKEN}?", checkout=str(world.app), uid="u1", codex_finding="f")
    world.stories = {"ABC-1": story(f"title {TOKEN}")}
    world.github[0] = world.repo_doc("acme/app", pr(1, [ctx("test")]))
    docs = world.write()
    seen = set()
    for item in docs[5]["items"]:
        facts, text = CONTRACT[item["kind"]].split(" | ")
        assert list(item) == ["kind", "key", "source", "written_at", "facts", "text"]
        assert list(item["facts"]) == facts.split() and list(item["text"]) == text.split()
        seen.add(item["kind"])
    assert seen == set(CONTRACT) - {"member_state", "brief"}
    raw = (world.folder / "5.json").read_text()
    assert TOKEN not in raw and raw.count("[REDACTED]") >= 3
    assert str(world.app) not in raw and "m-1" not in raw
    assert list(docs[5]) == [
        "schema_version",
        "document_id",
        "revision",
        "sources",
        "items",
        "members",
        "settings",
        "without_circle",
        "load",
        "commands",
        "message_to",
        "command_reach",
    ]
    assert docs[5]["members"] == [
        {
            "key": "ada",
            "name": "Ada",
            "running": True,
            "order_reach": "all",
            "ask_state": "no_channel",
        },
        {
            "key": "bo",
            "name": "Bo",
            "running": False,
            "order_reach": [],
            "ask_state": "not_running",
        },
    ]
    assert docs[5]["settings"] == {
        "work_item_url": "https://tickets.example.org/browse/{key}",
        "change_word": "PR",
    }


def test_a_value_weside_would_refuse_never_costs_the_batch(world):
    """One refused character, an empty name or a long one would refuse every item with it."""
    world.ask("Q1", ask="a\x00b\ud800c", key="", cause="x" * 300, checkout=str(world.app))
    [q] = items(world.write()[5], "question").values()
    assert q["text"]["ask"] == "abc" and q["facts"]["key"] is None
    assert len(q["facts"]["cause"]) == 200
    long = cd.github("o" * 39 + "/" + "r" * 100)
    assert len(long) == 64 and long != cd.github("o" * 39 + "/" + "r" * 99)


def test_the_file_is_private_from_its_first_byte(world, monkeypatch):
    modes = []
    dump = cd.json.dump
    monkeypatch.setattr(
        cd.json,
        "dump",
        lambda doc, fh, **kw: (
            modes.append(cd.os.fstat(fh.fileno()).st_mode & 0o777) or dump(doc, fh, **kw)
        ),
    )
    lay = world.lay
    lay()
    modes.clear()
    world.write(lay=False)
    assert modes == [0o600]
    assert (world.folder / "5.json").stat().st_mode & 0o777 == 0o600
    before = (world.folder / "5.json").read_bytes()
    monkeypatch.setattr(cd.os, "replace", lambda *_a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        world.write(1, lay=False)
    assert (world.folder / "5.json").read_bytes() == before
    assert [p.name for p in world.folder.iterdir() if p.name.startswith(".")] == []


def test_owners_are_member_keys(world):
    """AC 28: by key or by name, else the bare name in lower case; never the label."""
    world.stories = {"ABC-1": story(owners=["owner-ada", "owner-Bo", "owner-Quinn"])}
    [item] = items(world.write()[5], "work_item").values()
    assert item["facts"]["owners"] == ["ada", "bo", "quinn"]


def test_a_due_date_is_told_where_there_is_one(world):
    """Without one, or with one that is no date, the field is left out, not sent empty."""
    world.stories = {
        "ABC-1": story(due="2026-02-28"),
        "ABC-2": story(),
        "ABC-3": story(due="next week"),
    }
    got = items(world.write()[5], "work_item")
    assert got["ABC-1"]["facts"]["due"] == "2026-02-28"
    assert set(got) == {"ABC-1", "ABC-2", "ABC-3"}
    assert not [k for k in ("ABC-2", "ABC-3") if "due" in got[k]["facts"]]


def test_a_status_without_a_state_is_named_and_left_out(world, capsys):
    """An unknown state would make weside refuse the whole batch."""
    world.stories = {"ABC-1": story(status="Triage"), "ABC-2": story(status="IN REVIEW")}
    got = items(world.write()[5], "work_item")
    assert {k: i["facts"]["state"] for k, i in got.items()} == {"ABC-2": "in_review"}
    assert "ABC-1: status 'Triage'" in capsys.readouterr().err


# --- time: AC 6 ----------------------------------------------------------------------------------


def test_nothing_new_is_nothing_changed(world):
    """AC 6: busy for three hours, the line just as old; a minute later only the sources' time moved."""
    world.session("Ada", world.app, {"now": "builds"})
    world.stories = {"ABC-1": story(updated=at(400))}
    world.ask("Q1", uid="u1", checkout=str(world.app))
    first = world.write()[5]
    [ada] = items(first, "session").values()
    assert ada["facts"]["since"] == ada["facts"]["said_at"] == ada["written_at"] == at(180)
    assert first["revision"] == 1 and items(first, "work_item")["ABC-1"]["written_at"] == at(400)
    second = world.write(1, lay=False)[5]
    assert second["sources"]["board"]["collected_at"] == at(-1)
    for doc in (first, second):
        for source in doc["sources"].values():
            source["collected_at"] = None
    assert first == second
    # the line says the same again: a new `said_at`, no change; another word is one
    world.lines[0]["updated_at"] = at(-2)
    [ada] = items(world.write(2)[5], "session").values()
    assert (ada["facts"]["said_at"], ada["written_at"]) == (at(-2), at(180))
    assert ada["facts"]["since"] == at(180)
    world.lines[0]["now"] = "tests"
    third = world.write(3)[5]
    assert items(third, "session")["sid-Ada"]["written_at"] == at(-3) and third["revision"] == 3


# --- sources: AC 7, 16, 17 -----------------------------------------------------------------------


def break_sessions(world, monkeypatch):
    def fail():
        raise cd.worker_launch.LaunchError("no answer from /home/user/secret-host")

    monkeypatch.setattr(cd.session_listing, "default_rows", fail)
    world.agents = None


def break_board(world, monkeypatch):
    (world.state / "board.json").write_text("{")


def break_github(world, monkeypatch):
    world.github[0] = {"repo": "acme/app", "gap": "gh: secret-host refused"}


def break_tickets(world, monkeypatch):
    world.taken = 500


def break_second_query(world, monkeypatch):
    world.parked = None


def break_texts(world, monkeypatch):
    (world.state / "member-state" / "ada.json").write_text("[")


@pytest.mark.parametrize(
    "source, breaks, gap, kinds",
    [
        ("sessions", break_sessions, "failed", {"session"}),
        ("board", break_board, "failed", {"question", "open_end"}),
        ("github acme/app", break_github, "failed", {"change_request"}),
        ("tickets", break_tickets, "stale", {"work_item"}),
        ("tickets board", break_second_query, "missing", {"work_item"}),
        ("member_states", break_texts, "failed", {"member_state"}),
    ],
)
def test_a_source_fails_alone(world, monkeypatch, capsys, source, breaks, gap, kinds):
    """AC 16: its code, its items as last read, every other source as before; the error's own words
    only on the terminal."""
    world.session("Ada", world.app, {"now": "builds", "keys": ["ABC-1"]})
    world.stories = {"ABC-1": story()}
    world.parked = {"ABC-9": story(status="ON_HOLD")}
    world.ask("Q1", uid="u1", checkout=str(world.app))
    red = pr(1, [ctx("test", conclusion="FAILURE", done=at(20))])
    world.github[0] = world.repo_doc("acme/app", red)
    (world.state / "member-state").mkdir()
    text = {"text": "fine", "written_at": at(9), "session_id": "s", "checkout": str(world.app)}
    (world.state / "member-state" / "ada.json").write_text(json.dumps(text))
    first = world.write()[5]
    assert all(s["read"] and s["gap"] is None for s in first["sources"].values())
    world.lay()
    breaks(world, monkeypatch)
    if source != "board":
        world.lay()
    if world.agents is None:
        world.agents = []
        until = UNTIL + timedelta(minutes=1)
        cd.write(world.folder, world.app, until, cd.Log(), cache=world.cache)
        second = json.loads((world.folder / "5.json").read_text())
    else:
        second = world.write(1, lay=False)[5]
    got = second["sources"][source]
    assert (got["read"], got["gap"]) == (False, gap)
    # the time it was last read, never now
    assert got["collected_at"] == (
        at(500) if gap == "stale" else first["sources"][source]["collected_at"]
    )
    old = {(i["kind"], i["key"]): i for i in first["items"]}
    new = {(i["kind"], i["key"]): i for i in second["items"]}
    assert {k: v for k, v in new.items() if k[0] in kinds} == {
        k: v for k, v in old.items() if k[0] in kinds
    }
    assert set(new) == set(old)
    others = {n: s for n, s in second["sources"].items() if n != source}
    if source != "tickets":  # the second section has the snapshot's age
        assert all(s["read"] for s in others.values())
    assert "secret-host" not in json.dumps(second)
    if gap == "failed":
        assert capsys.readouterr().err


def test_sources_that_were_never_there(world):
    """A folder, a snapshot, a cache nobody wrote yet: `missing`, and no time."""
    world.lay()
    (world.state / "board-tickets.json").unlink()
    for f in world.cache.iterdir():
        f.unlink()
    sources = world.write(lay=False)[5]["sources"]
    for source in ("member_states", "tickets", "tickets board", "github acme/app"):
        assert (sources[source]["gap"], sources[source]["collected_at"]) == ("missing", None), (
            source
        )


def test_no_call_to_github(world, monkeypatch):
    """AC 7: every way to it fails; the open PRs come from the reader's cache."""

    def refuse(*_a, **_k):
        raise AssertionError("asked GitHub")

    monkeypatch.setattr(cd.fr, "gh_runner", refuse)
    monkeypatch.setattr(cd.gh_source, "read_all", refuse)
    monkeypatch.setattr(cd.zentrale, "read_slow", refuse)
    running = pr(3, [ctx("test", "IN_PROGRESS", None, started=at(4))])
    world.github[0] = world.repo_doc("acme/app", running)
    change = items(world.write()[5], "change_request")["acme/app#3"]
    assert change["facts"]["checks"] == "running"
    assert change["facts"]["url"] == "https://github.com/acme/app/pull/3"


def test_a_repo_that_goes_takes_its_items_with_it(world):
    """Named as read and empty for a day: a carrier that was down for the one run still hears it."""
    world.github[1] = world.repo_doc("acme/site", pr(1, [ctx("test")]))
    assert items(world.write()[5], "change_request")
    world.list_repos(world.app)
    for minutes, there in ((1, True), (60, True), (24 * 60 + 2, False)):
        doc = world.write(minutes)[5]
        source = doc["sources"].get("github acme/site")
        assert not items(doc, "change_request") and (source is not None) is there, minutes
        if source:
            assert (source["read"], source["collected_at"]) == (True, at(-1))


def test_a_listed_repo_needs_no_checkout_here(world):
    """A member's extra repo that no list names is read by the command centre and named nowhere."""
    world.list_repos(world.app, "Acme/Vault")
    crew = json.loads((world.app / ".weside" / "crew.json").read_text())
    crew["members"]["bo"]["extra_repos"] = ["../more"]
    (world.app / ".weside" / "crew.json").write_text(json.dumps(crew))
    repo(world.app.parent / "more", None, "acme/more")
    red = [ctx("test", conclusion="FAILURE")]
    world.github = [world.repo_doc(f"acme/{r}", pr(8, red)) for r in ("vault", "more")]
    docs = world.write()
    assert set(items(docs[5], "change_request")) == {"acme/vault#8"}
    assert "acme/more" not in json.dumps(docs)


def test_a_broken_crew_file_keeps_everything_and_names_nobody(world):
    """AC 25: `members` is missing, not empty: weside keeps the ones it has."""
    world.session("Ada", world.app)
    first = world.write()[5]
    (world.app / ".weside" / "crew.json").write_text('{"version": 2, "members": 3}')
    second = world.write(1, lay=False)[5]
    assert "members" not in second and second["items"] == first["items"]
    assert {s["gap"] for s in second["sources"].values()} == {"failed"}


# --- sessions ------------------------------------------------------------------------------------


def test_what_a_session_says(world):
    """A worker's key and starter from the launcher's log, a member by its session's name, a wait
    on a role; an unknown activity is none."""
    world.session("Ada", world.app, {"now": "x", "waiting_on": "architecture", "since": at(20)})
    worker = {"kind": "background", "state": "working", "status": None}
    world.session("ABC-7-build", world.app, **worker)
    launched = {
        "name": "ABC-7-build",
        "key": "ABC-7",
        "starter": "Ada",
        "starter_session": "sid-Ada",
    }
    folder = cd.worker_supervisor.state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    jsonl(folder / "launched.jsonl", [{**launched, "ts": at(60)}])
    marker = {"name": "ABC-7-build", "starter": "Ada", "session_id": "sid-ABC-7-build"}
    (world.app / ".we-worker").mkdir()
    (folder / "ABC-7-build.json").write_text(json.dumps(marker))
    got = {i["facts"]["name"]: i["facts"] for i in items(world.write()[5], "session").values()}
    ada = got["Ada"]
    assert (ada["member"], ada["crew_role"], ada["waiting_on"]) == (
        "ada",
        "coordinator",
        "architecture",
    )
    assert ada["since"] == at(20) and ada["started_by"] is None
    assert got["ABC-7-build"]["keys"] == ["ABC-7"]


@pytest.mark.parametrize(
    "kind, activity, on",
    [
        ("working", "working", None),
        ("waiting:human", "waiting:human", "human"),
        ("waiting:architecture", "waiting:role", "architecture"),
        ("waiting:ci", "waiting:ci", None),
        ("no-data", None, None),
        ("waiting:lock", None, None),
        (None, None, None),
    ],
)
def test_an_activity_leaves_in_the_contracts_words(world, monkeypatch, kind, activity, on):
    world.session("Ada", world.app, {"now": "x"})
    row = {"sid-Ada": {"kind": kind, "since": at(7)}} if kind else {}
    monkeypatch.setattr(cd.Run, "activity", lambda _self: row)
    facts = items(world.write()[5], "session")["sid-Ada"]["facts"]
    assert (facts["activity"], facts["waiting_on"]) == (activity, on)


@pytest.mark.parametrize("asks", [False, True])
@pytest.mark.parametrize("kind", ["waiting:human", "waiting:architecture", "blocked"])
def test_a_parked_session_waits_only_through_an_open_question(world, monkeypatch, kind, asks):
    """Its line still names whom it waited for, and an open blocked event says the same."""
    line = {"now": "x", "state": "parked", "waiting_on": "human", "since": at(90)}
    world.session("Ada", world.app, {**line, "blocked": {"kind": "chat", "since": at(80)}})
    if asks:
        world.ask("Q1", minutes=30, uid="u1", checkout=str(world.app))
    act = {"sid-Ada": {"kind": kind, "since": at(80)}}
    monkeypatch.setattr(cd.Run, "activity", lambda _self: act)
    doc = world.write()[5]
    facts = items(doc, "session")["sid-Ada"]["facts"]
    got = (facts["activity"], facts["waiting_on"], facts["blocked_kind"], facts["since"])
    if asks:
        assert got == ("waiting:human", "human", None, at(30))
    else:
        assert got == ("idle", None, None, at(90))
    assert {i["facts"]["end_kind"] for i in items(doc, "open_end").values()} == (
        {"question"} if asks else set()
    )


@pytest.mark.parametrize("asker, activity", [("sid-Ada", "waiting:human"), ("sid-old", "idle")])
def test_a_namesakes_question_is_no_wait_of_a_parked_session(world, monkeypatch, asker, activity):
    """The session that asked had the same name and is another one."""
    world.session("Ada", world.app, {"now": "x", "state": "parked", "since": at(90)})
    world.ask("Q1", uid="u1", checkout=str(world.app), asker_id=asker)
    act = {"sid-Ada": {"kind": "waiting:human", "since": at(30)}}
    monkeypatch.setattr(cd.Run, "activity", lambda _self: act)
    assert items(world.write()[5], "session")["sid-Ada"]["facts"]["activity"] == activity


FAKE_CLAUDE = """#!/bin/sh
[ "$1" = agents ] || exit 1
dir="${CLAUDE_CONFIG_DIR:-$HOME}"
[ -f "$dir/hangs" ] && exec sleep 30
cat "$dir/agents.json"
"""


@pytest.mark.parametrize(
    "env",
    [
        {"WESIDE_COMPANION": "Ada", "WE_ROLE": "master", "WE_ROLE_ID": "coordinator"},
        {"WE_ROLE": "master"},
        {"WE_ROLE": "worker"},
        {},
    ],
)
def test_a_role_is_the_same_where_no_process_can_be_read(world, monkeypatch, env):
    """AC 15: without `/proc` the session's own note tells what its environment tells elsewhere."""
    sid = world.session("visitor", world.app)
    monkeypatch.setattr(cd.start, "env_values", lambda *_a: env)
    want = items(world.write()[5], "session")[sid]["facts"]
    assert want["member"] == ("ada" if len(env) == 3 else None)
    monkeypatch.setattr(cd.start, "env_values", lambda *_a: None)
    if env:  # the note is what makes the difference
        assert items(world.write(1)[5], "session")[sid]["facts"] != want
    crew_circle.note_session(world.app, sid, {**env, "WESIDE_TOKEN": TOKEN})
    (gone := world.folder / "sessions" / "sid-gone.json").write_text("{}")
    os.utime(gone, (1, 1))
    doc = world.write(2)[5]
    assert not gone.exists()
    told = items(doc, "session")[sid]["facts"]
    asked = ("role", "member", "crew_role", "is_companion")
    assert [told[f] for f in asked] == [want[f] for f in asked]
    if want["member"]:
        assert running(doc)["ada"] is True


def test_the_note_of_a_session_that_is_gone_is_dropped(world):
    """Not one written a moment ago, whose session no listing has yet, and none on a doubt."""
    here, gone, new = world.session("here", world.app), "sid-gone", "sid-new"
    notes = world.folder / "sessions"
    for sid in (here, gone, new):
        crew_circle.note_session(world.app, sid, {})
    for sid in (here, gone):
        os.utime(notes / f"{sid}.json", (1, 1))

    def run(unread):
        r = cd.Run(world.app / ".weside" / "crew.json", CREW, 5, UNTIL, cd.Log(), {}, None, None)
        r.unread_listing = unread
        r.drop_notes(cd.crew_view.live_rows(world.agents))
        return {f.stem for f in notes.glob("*.json")}

    assert run(True) == {here, gone, new}
    assert run(False) == {here, new}


@pytest.fixture
def profiles(world, tmp_path, monkeypatch):
    """`lay(rows, a=rows, b=rows)`: what `claude agents` lists by default and per profile folder;
    `run(minutes)`: one run that asks it."""
    (tmp_path / "bin").mkdir()
    claude = tmp_path / "bin" / "claude"
    claude.write_text(FAKE_CLAUDE)
    claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{claude.parent}{os.pathsep}{os.environ['PATH']}")
    root = cd.session_listing.claude_home.swap_sessions()

    def lay(default, **more):
        for folder, rows in [(world.home, default), *((root / k, v) for k, v in more.items())]:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "agents.json").write_text(json.dumps(rows))

    def run(minutes=0):
        world.lay()
        until = UNTIL + timedelta(minutes=minutes)
        cd.write(world.folder, world.app, until, cd.Log(), cache=world.cache)
        return {int(f.stem): json.loads(f.read_text()) for f in world.folder.glob("[0-9].json")}

    return lay, run, root


def launched_by_ada(world) -> None:
    folder = cd.worker_supervisor.state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    line = {"name": "ABC-7-build", "key": "ABC-7", "starter": "Ada", "starter_session": "sid-Ada"}
    jsonl(folder / "launched.jsonl", [{**line, "ts": at(60)}])


def test_a_session_of_an_extra_profile_is_there_once(world, profiles):
    """Two profiles list it, the default one lists it as ended; each session goes by its own place."""
    lay, run, _root = profiles
    world.session("ABC-7-build", world.app, kind="background")
    world.session("Ada", world.app)
    world.session("site-chat", world.site)
    world.session("wanderer", world.plain)
    world.session("lab-master", world.other)
    launched_by_ada(world)
    worker, ada, site, plain, lab = world.agents
    ended = {**ada, "pid": 0, "status": None, "kind": "background", "state": "done"}
    old = {**worker, "name": "old", "sessionId": "sid-old", "status": None}
    site = {**site, "state": "blocked"}
    lay([worker, ended], a=[ada, site, plain, lab, old], b=[ada, {**worker, "name": "twice"}])
    docs = run()
    assert [i["facts"]["name"] for i in docs[5]["items"] if i["kind"] == "session"] == [
        "ABC-7-build",
        "Ada",
        "site-chat",
    ]
    assert items(docs[5], "session")["sid-ABC-7-build"]["facts"]["started_by"] == "sid-Ada"
    assert items(docs[5], "session")["sid-site-chat"]["facts"]["state"] == "blocked"
    assert docs[5]["without_circle"] == 1
    assert not items(docs[5], "open_end")  # the ended row is no died worker while it runs
    for hidden in ("wanderer", "lab-master", "twice", "sid-old"):
        assert hidden not in json.dumps(docs)


@pytest.mark.parametrize("breaks", ["broken", "hangs"])
def test_an_unread_profile_hides_no_session(world, profiles, monkeypatch, capsys, breaks):
    """Its own stay as last read while they run, the others are read; it is one line on the terminal."""
    lay, run, root = profiles
    world.session("ABC-7-build", world.app, kind="background")
    world.session("Ada", world.app, {"now": "leads"})
    world.session("gone", world.app)
    world.session("newcomer", world.app)
    world.session("moved", world.site)
    launched_by_ada(world)
    worker, ada, gone, newcomer, moved = world.agents
    lay([worker], a=[ada, gone, moved], b=[])
    first = run()
    assert names(first[5]) == {"ABC-7-build", "Ada", "gone", "moved"}
    lay([worker, newcomer], b=[])
    if breaks == "broken":
        (root / "a" / "agents.json").write_text("{")
    else:
        monkeypatch.setattr(cd.worker_launch, "AGENTS_TIMEOUT_S", 2)
        (root / "a" / "hangs").write_text("")
    dead = gone["pid"]
    monkeypatch.setattr(cd.worker_supervisor.wl, "_pid_lives", lambda p: int(p) not in (0, dead))
    world.lines[0]["now"] = "says more"
    world.list_repos(world.app)  # its place counts for a kept session too
    second = run(1)
    assert names(second[5]) == {"ABC-7-build", "Ada", "newcomer"}
    kept = items(second[5], "session")
    assert kept["sid-Ada"] == items(first[5], "session")["sid-Ada"]
    assert kept["sid-ABC-7-build"]["facts"]["started_by"] == "sid-Ada"
    assert second[5]["sources"]["sessions"]["read"] is True
    assert capsys.readouterr().err.count("sessions of profile") == 1
    # read again, it says what is so now; a profile that is gone keeps nothing
    lay([worker], a=[ada])
    (root / "a" / "hangs").unlink(missing_ok=True)
    assert items(run(2)[5], "session")["sid-Ada"]["text"]["doing"] == "says more"
    shutil.rmtree(root / "a")
    assert names(run(3)[5]) == {"ABC-7-build"}


def test_the_crew_file_says_whose_backlog_a_member_may_order(world):
    """Product and the coordinator every one, another member its components, else none."""
    crew = json.loads((world.app / ".weside" / "crew.json").read_text())
    crew["roles"] = {"product": "pat", "coordinator": "ada", "architecture": "bo"}
    crew["members"]["pat"] = {"name": "Pat", "components": ["Shop"]}
    crew["members"]["bo"]["components"] = ["Architecture", "Infra"]
    crew["members"]["cy"] = {"name": "Cy"}
    (world.app / ".weside" / "crew.json").write_text(json.dumps(crew))
    members = {m["key"]: m["order_reach"] for m in world.write()[5]["members"]}
    assert members == {"ada": "all", "pat": "all", "bo": ["Architecture", "Infra"], "cy": []}


def test_a_member_says_whether_its_session_can_be_asked_for_its_state(world):
    """Red arm: a session with a tail that is parked, or one whose tail is gone, offered as `yes`."""
    config = world.app / ".weside" / "config.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), "events": {"routes": {}}}))
    world.session("Ada", world.app)
    events = cd.crew_commands.ep.events_dir(world.app)
    (events / "presence").mkdir(parents=True)

    def asked(**more):
        tail = {"name": "a", "session_id": "sid-Ada", "heartbeat": time.time(), **more}
        (events / "presence" / "a.json").write_text(json.dumps(tail))
        return {m["key"]: m["ask_state"] for m in world.write()[5]["members"]}

    assert asked() == {"ada": "yes", "bo": "not_running"}
    assert asked(parked=True)["ada"] == "parked"
    assert asked(heartbeat=time.time() - 600)["ada"] == "no_channel"


def state_of_access(world, **state) -> None:
    folder = cd.crew_circle.folder(world.state)
    folder.mkdir(exist_ok=True)
    (folder / cd.crew_wishes.STATE).write_text(json.dumps(state))


def access_file(world) -> Path:
    path = world.home / ".weside" / "crew" / "ticket-access.json"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    own = {"folder": os.path.realpath(world.app), "address": "https://acme.atlassian.net"}
    own.update(account="bot@example.com", command=["vault", "--"], variable="TICKET_TOKEN")
    path.write_text(json.dumps([own]))
    path.chmod(0o600)
    return path


def test_a_wish_is_offered_once_the_access_has_worked(world):
    """Red arms: an offer without the access file, or before it ever worked; one that goes with a
    lock; a source whose time moves on while the access is locked."""
    crew = json.loads((world.app / ".weside" / "crew.json").read_text())
    crew["members"]["bo"]["components"] = ["Shop"]
    crew["members"]["cy"] = {"name": "Cy"}
    (world.app / ".weside" / "crew.json").write_text(json.dumps(crew))
    name = cd.crew_wishes.SOURCE

    def offer(minutes):
        doc = world.write(minutes)[5]
        may = {m["key"]: m["may_wish"] for m in doc["members"] if "may_wish" in m}
        return may, doc["sources"].get(name)

    worked = {"checked_at": at(1), "worked_at": at(1), "gap": None}
    state_of_access(world, **worked)
    assert offer(0) == ({}, None)  # no access file
    path = access_file(world)
    state_of_access(world, checked_at=at(1), worked_at=None, gap="locked")
    assert offer(1) == ({}, None)
    state_of_access(world, **worked)
    every = dict.fromkeys(("park", "wake", "select", "to_backlog"), "all")
    may = {"ada": every, "bo": {"park": ["Shop"], "wake": ["Shop"]}}
    source = {"collected_at": at(1), "every_s": 300, "read": True, "gap": None}
    assert offer(2) == (may, source)
    for gap in ("locked", "refused", "unreachable"):
        state_of_access(world, checked_at=at(0), worked_at=at(1), gap=gap)
        assert offer(3) == (may, {**source, "read": False, "gap": gap})
    path.unlink()
    may, source = offer(4)
    assert may == {} and source["read"] is True  # the farewell of any source that is gone


def test_a_wish_is_offered_in_the_crews_own_circle_alone(world):
    name(world.site, 6)
    world.session("site-build", world.site)
    access_file(world)
    state_of_access(world, checked_at=at(1), worked_at=at(1), gap=None)
    docs = world.write()
    assert all(cd.crew_wishes.SOURCE not in d["sources"] for c, d in docs.items() if c != 5)
    assert any("may_wish" in m for m in docs[5]["members"])


def test_a_change_of_the_tickets_or_of_the_access_writes_at_once(world):
    world.lay()
    folder = cd.crew_circle.folder(world.state)
    watch = (world.state / "board.json", world.state / "member-state", folder)
    seen = cd._marks(*watch)
    os.utime(world.state / "board-tickets.json", (1, 1))
    after = cd._marks(*watch)
    state_of_access(world, gap="locked")
    assert seen != after != cd._marks(*watch)


def running(doc) -> dict:
    return {m["key"]: m["running"] for m in doc["members"]}


@pytest.mark.parametrize(
    ("case", "said"),
    [
        ("nobody", False),
        ("in the document", True),
        ("bound to another name", True),
        ("a free window", False),
        ("a listing unread", None),
        ("a listing with a row nobody can use", None),
        ("the profiles' folder unread", None),
        ("the default listing unread", None),
        ("the default listing is no list", None),
        ("the default listing holds no row", None),
        ("a default row nobody can use", None),
        ("a second window of its name", None),
        ("in a repo of no crew", None),
        ("in another crew's repo", None),
        ("in a repo two crews list", None),
        ("in a folder that is gone", None),
    ],
)
def test_a_member_is_not_running_only_where_every_session_is_known(
    world, profiles, monkeypatch, case, said
):
    lay, run, root = profiles
    world.crews(world.app, world.other)
    place = {
        "in the document": world.site,
        "in a repo of no crew": world.plain,
        "in another crew's repo": world.other,
        "in a repo two crews list": world.site,
        "in a folder that is gone": world.app.parent / "removed",
    }.get(case)
    if case == "in a repo two crews list":
        world.list_repos(world.other, "acme/site")
    if case == "bound to another name":
        world.session("a-window", world.app)
        binding = lambda sid: "Bo" if sid == "sid-a-window" else None  # noqa: E731
        monkeypatch.setattr(cd.identity_cache, "read_binding", binding)
    if case == "a free window":
        world.session("window", world.plain)
    if place:
        world.session("Bo", place)
    rows = world.agents
    if case == "a listing with a row nobody can use":
        world.session("Bo", world.app)
        rows = [{k: v for k, v in world.agents.pop().items() if k != "sessionId"}]
    lay([], a=rows)
    if case == "a listing unread":
        (root / "a" / "agents.json").write_text("{")
    if case == "the default listing unread":
        (world.home / "agents.json").write_text("{")
    if case == "the default listing is no list":
        (world.home / "agents.json").write_text('{"agents": []}')
    if case == "the default listing holds no row":
        (world.home / "agents.json").write_text('["x"]')
    if case == "a default row nobody can use":
        lay([{"name": "Bo", "pid": 10_000_099}, *rows])
    if case == "a second window of its name":  # no pin of it can be read
        world.session("Bo (2)", world.app)
        lay(world.agents)
    if case == "the profiles' folder unread":
        monkeypatch.setattr(cd.session_listing, "profiles_told", lambda: False)
    doc = run()[5]
    unknown = any(word in case for word in ("unread", "row", "no list"))
    assert running(doc) == {
        "ada": None if unknown else False,
        "bo": said,
    }
    assert set(doc["members"][0]) == {"key", "name", "running", "order_reach", "ask_state"}
    assert {m["key"]: m["ask_state"] for m in doc["members"]} == {
        k: {False: "not_running", True: "no_channel", None: None}[r]
        for k, r in running(doc).items()
    }


@pytest.mark.parametrize("answer", ['{"error": "x"}', '["x"]'])
def test_a_default_listing_of_another_shape_takes_no_session_away(world, profiles, answer):
    lay, run, _root = profiles
    world.session("Ada", world.app)
    lay(world.agents)
    before = run()[5]
    (world.home / "agents.json").write_text(answer)
    doc = run(1)[5]
    assert items(doc, "session") == items(before, "session") and names(doc) == {"Ada"}
    assert doc["sources"]["sessions"]["read"] is False


def test_a_member_whose_session_was_there_is_unknown_once_no_listing_is_read(world, profiles):
    """Its row stays as last read; the source says that it was not read."""
    lay, run, _root = profiles
    world.session("Bo", world.site)
    lay(world.agents)
    assert running(run()[5]) == {"ada": False, "bo": True}
    (world.home / "agents.json").write_text("{")
    doc = run(1)[5]
    assert running(doc) == {"ada": None, "bo": True}
    assert doc["sources"]["sessions"]["read"] is False


@pytest.mark.parametrize("held", ["[1]", '{"TAG": 3}', '{"TAG": [3, null]}', '{"TAG": {"x": 1}}'])
def test_a_misshapen_last_listing_ends_no_run(world, profiles, held):
    lay, run, root = profiles
    world.session("Ada", world.app)
    lay(world.agents, **{"1-a": []})
    (root / "1-a" / "agents.json").write_text("{")
    world.folder.mkdir()
    (world.folder / cd.PROFILES).write_text(
        held.replace("TAG", cd.session_listing.profile_tag(root / "1-a"))
    )
    assert names(run()[5]) == {"Ada"}


def test_a_profiles_name_and_its_other_fields_stay_out(world, profiles, capsys):
    """The folder is named after an account; what the listing adds one day is not kept here."""
    lay, run, root = profiles
    world.session("Ada", world.app, prompt="private words")
    lay([], **{"3-me@example.com": world.agents, "me@example.org": []})
    run()
    raw = (world.folder / cd.PROFILES).read_text()
    assert "private words" not in raw and "sid-Ada" in raw
    for folder in root.iterdir():
        (folder / "agents.json").write_text("{")
    assert names(run(1)[5]) == {"Ada"}
    err = capsys.readouterr().err
    assert "sessions of profile 3-" in err and err.count("not read") == 2
    assert "example" not in err + (world.folder / cd.PROFILES).read_text()


# --- the main verdict ----------------------------------------------------------------------------


def test_no_test_result_yet_is_a_gap_of_a_read_source_and_no_red_row(world):
    red = {"state": "red", "line": "main: tests red", "fetched_at": at(1)}
    world.main = red
    first = world.write()[5]
    assert "red:main:main" in items(first, "open_end")
    world.main = {**red, "state": "awaiting", "line": "main: no test result yet"}
    doc = world.write(1)[5]
    source = doc["sources"]["main"]
    assert (source["read"], source["gap"]) == (True, "awaiting_verdict")
    assert source["collected_at"] == at(1) and not items(doc, "open_end")
    world.main["fetched_at"] = at(500)
    source = world.write(2)[5]["sources"]["main"]
    assert (source["read"], source["gap"]) == (False, "stale")
    world.main = {**red, "state": "green", "line": "green"}
    source = world.write(3)[5]["sources"]["main"]
    assert (source["read"], source["gap"]) == (True, None)


# --- questions: AC 18 ----------------------------------------------------------------------------


def test_a_question_keeps_its_key_and_a_reused_number_gets_another(world):
    world.ask("Q7", uid="first", checkout=str(world.app))
    world.ask("Q8")  # before the log had ids
    keys = {i["facts"]["question_id"]: k for k, i in items(world.write()[5], "question").items()}
    assert keys["Q7"] == "first"
    again = {i["facts"]["question_id"]: k for k, i in items(world.write(1)[5], "question").items()}
    assert again == keys
    (world.state / "board-questions.jsonl").unlink()
    world.queue.clear()
    world.ask("Q7", minutes=1, uid="second", checkout=str(world.app))
    world.ask("Q8", minutes=1)
    new = set(items(world.write(2)[5], "question"))
    assert len(new) == 2 and not new & set(keys.values())


def test_a_question_says_how_it_ended(world):
    closing = {
        "Q1": ("answers", {"answer": "accept"}, "answered"),
        "Q2": ("answers", {"answer": "deny"}, "answered"),
        "Q3": ("answers", {"answer": "withdraw"}, "withdrawn"),
        "Q4": ("answers", {"answer": "pr_merged"}, "superseded"),
        "Q5": ("questions", {"outcome": "withdrawn"}, "withdrawn"),
        "Q6": ("questions", {"outcome": "replaced"}, "superseded"),
        "Q7": ("questions", {"outcome": "pruned"}, "withdrawn"),
    }
    for qid in closing:
        world.ask(qid, item=False, checkout=str(world.app), uid=qid)
    for qid, (log, line, _state) in closing.items():
        with (world.state / f"board-{log}.jsonl").open("a") as fh:
            fh.write(json.dumps({"id": qid, "ts": at(10), **line}) + "\n")
    world.ask("Q8", minutes=60 * 24 * 40, checkout=str(world.app), uid="Q8")  # open since long
    world.ask("Q9", minutes=60 * 24 * 40, item=False, checkout=str(world.app), uid="Q9")
    got = {
        i["facts"]["question_id"]: (i["facts"]["state"], i["facts"]["closed_at"])
        for i in items(world.write()[5], "question").values()
    }
    want = {qid: (state, at(10)) for qid, (_log, _line, state) in closing.items()}
    assert got == {**want, "Q8": ("open", None)}  # closed ones for 30 days


def replied(world, qid, **more) -> dict:
    """The question's facts and text after one answer line and the ledger rows `rows`."""
    rows = more.pop("rows", ())
    line = {"id": qid, "answer": "accept", "ts": at(10), "session": "pane", **more}
    jsonl(world.state / "board-answers.jsonl", [line])
    ledger = [{"id": qid, "answer_ts": at(10), "delivered": True, "ts": at(9), **r} for r in rows]
    jsonl(world.state / "board-deliveries.jsonl", ledger)
    [q] = items(world.write()[5], "question").values()
    return {**q["facts"], **q["text"]}


@pytest.mark.parametrize("answer", ["accept", "followup", "stale_head", "pr_merged"])
@pytest.mark.parametrize("via", [None, "chat", "ticket", "weside"])
def test_a_question_brings_its_answer_whoever_wrote_it(world, answer, via):
    world.ask("Q1", checkout=str(world.app), uid="u1")
    more = {"answered_at": at(700)} if via == "weside" else {}
    if answer == "pr_merged" and via:
        more["detail"] = "already_merged"
    got = replied(world, "Q1", answer=answer, via=via, quote=f"with {TOKEN}", **more)
    by = None if answer == "pr_merged" else "board"  # `board.py close-merged`: nobody answered
    assert (got["answer"], got["answered_via"]) == (answer, via or by)
    assert got["answered_at"] == (at(700) if via == "weside" else at(10))
    assert got["answer_text"] == "with [REDACTED]"
    assert (got["delivered_to"], got["delivered_as"], got["delivered_at"]) == (None, None, None)


def test_a_press_on_a_merged_change_request_was_made_on_the_board(world):
    world.ask("Q1", checkout=str(world.app), uid="u1")
    got = replied(world, "Q1", answer="pr_merged", detail="already_merged")
    assert got["answered_via"] == "board"


def test_the_answer_that_closed_it_stands_not_the_last_line(world):
    world.ask("Q1", checkout=str(world.app), uid="u1")
    lines = [("followup", 12), ("deny", 11), ("update", 10)]
    rows = [{"id": "Q1", "answer": a, "ts": at(m)} for a, m in lines]
    jsonl(world.state / "board-answers.jsonl", rows)
    [q] = items(world.write()[5], "question").values()
    assert (q["facts"]["answer"], q["facts"]["answered_at"]) == ("deny", at(11))


@pytest.mark.parametrize(
    ("rows", "want"),
    [
        ([{"role": "asker", "to": "Ada"}], ("Ada", "asker")),
        ([{"role": "asker", "to": "Ada", "delivered": False}], (None, None)),
        # a notice took the delivery back, the starter got it instead
        (
            [
                {"role": "asker", "to": "Ada"},
                {"role": "asker", "to": "Ada", "delivered": False, "ts": at(8)},
                {"role": "starter", "to": "Bo", "ts": at(7)},
            ],
            ("Bo", "starter"),
        ),
        ([{"role": "route", "to": "Cy"}], (None, "route")),  # a session of another circle
        ([{"role": "coordinator", "to": "Bo"}, {"role": "owner", "to": "Bo"}], (None, None)),
        ([{"role": "coordinator", "to": "Ada"}], ("Ada", "asker")),  # it asked itself
    ],
)
def test_a_question_says_which_session_has_the_answer(world, rows, want):
    world.session("Ada", world.app)
    world.session("Bo", world.app)
    world.session("Cy", world.other)
    world.ask("Q1", checkout=str(world.app), uid="u1", asker_id="sid-Ada")
    got = replied(world, "Q1", rows=rows)
    assert (got["delivered_to"], got["delivered_as"]) == want
    when = max((r.get("ts", at(9)) for r in rows if r.get("delivered", True)), default=None)
    assert got["delivered_at"] == (when if want[1] else None)
    world.agents.clear()  # the sessions ended: who got it does not change
    [q] = items(world.write(1)[5], "question").values()
    assert q["facts"]["delivered_to"] == want[0]


def test_an_answer_in_the_askers_own_chat_is_with_it(world):
    world.session("Ada", world.app)
    world.ask("Q1", checkout=str(world.app), uid="u1", asker_id="sid-Ada")
    got = replied(world, "Q1", session="Ada", via="chat")
    assert (got["delivered_to"], got["delivered_as"], got["delivered_at"]) == (
        "Ada",
        "asker",
        at(10),
    )


def test_the_board_keeps_its_names_the_document_has_the_contracts(world):
    fields = {"codex_finding": "#3 a race", "codex_reason": "cannot happen"}
    ask = "merge?\n" + cd.boardlib._codex_line(fields)
    link = "https://github.com/acme/app/pull/4"
    world.ask("Q1", ask=ask, pr_url=link, one_way="money", kind="task", head="a" * 40, **fields)
    [q] = items(world.write()[5], "question").values()
    assert q["text"]["ask"] == "merge?"
    assert q["text"]["skipped_finding"] == "#3 a race"
    assert q["text"]["skipped_finding_reason"] == "cannot happen"
    got = [q["facts"][f] for f in ("change_url", "one_way", "question_kind", "urgent", "head")]
    assert got == [link, "money", "task", False, "a" * 40]


# --- the machine: AC 15, 23, 31 ------------------------------------------------------------------


def test_without_a_circle_nothing_is_written(world, capsys):
    """AC 15: no document, no folder, no id."""
    for place in (world.app, world.site):
        name(place, None)
    world.session("Ada", world.app)
    assert world.write() == {}
    assert cd.main(["once", "--from", str(world.app)]) == 0
    assert "nothing written" in capsys.readouterr().out
    assert not world.folder.exists() and not (world.home / ".weside").exists()


def test_the_commands_of_a_circle_and_how_far_they_got(world, monkeypatch):
    """An offer goes to the crew's own circle and is no news; a run that moved is."""
    docs_before = world.write()
    events = {"events": {"routes": {}}, "weside": {"circle_id": 5}}
    (world.app / ".weside" / "config.json").write_text(json.dumps(events))
    first = world.write(1)
    assert set(first) == {5} and first[5]["commands"][0]["name"] == "state"
    assert first[5]["command_reach"] == {}
    assert (docs_before[5]["message_to"], first[5]["message_to"]) == (None, {"name": "Ada"})
    world.session("Ada", world.app)
    second = world.write(2)
    (world.folder / "5.runs").mkdir()
    eid, session = str(uuid.uuid4()), {"id": "sid-Ada", "name": "Ada", "workers": 0}
    run = {"command": "state", "result": None, "started_at": 1.0, "versions": []}
    run["sessions"] = [{**session, "missed": None, "latest": 2.0}]
    (world.folder / "5.runs" / f"{eid}.json").write_text(json.dumps(run))
    third = world.write(3)
    assert third[5]["revision"] == second[5]["revision"] + 1
    want = {**session, "arrived_at": None, "missed": None, "reply": None}
    assert third[5]["command_reach"] == {eid: {"sessions": [want], "versions": []}}
    (world.app / ".weside" / "crew.json").write_text("{half")
    # the crew's own state folder stands in the file nobody can read now
    monkeypatch.delenv("WE_STATE_DIR", raising=False)
    broken = world.write(4)
    assert broken[5]["command_reach"] == third[5]["command_reach"]
    assert "commands" not in broken[5]  # weside keeps the last offer
    assert "message_to" not in broken[5]


def test_the_machines_id_is_made_once(world):
    """AC 23: a fresh process, an empty state directory, two that start at once, an unreadable file."""
    path = world.home / ".weside" / "crew" / "document_id"
    code = "import sys; sys.path.insert(0, sys.argv[1]); import crew_document; print(crew_document.document_id())"
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(HERE)], stdout=subprocess.PIPE, text=True
        )
        for _ in range(4)
    ]
    ids = {p.communicate()[0].strip() for p in procs}
    assert len(ids) == 1 and ids == {path.read_text().strip()}
    assert path.stat().st_mode & 0o777 == 0o600
    assert world.write()[5]["document_id"] in ids
    for f in world.folder.iterdir():
        f.unlink()
    assert world.write(1)[5]["document_id"] in ids
    for broken in (b"", b"\xff\xfe", b"two words"):
        path.write_bytes(broken)
        with pytest.raises(cd.DocumentError, match="document_id"):
            world.write(2)
        assert path.read_bytes() == broken


def test_one_collector_and_it_ends_when_the_plugin_changes(world, monkeypatch, capsys):
    """AC 31, and the lock `/we:setup` reads."""
    monkeypatch.setattr(cd, "POLL_S", 0.01)
    monkeypatch.setattr(cd, "SETTLE_S", 0)
    monkeypatch.setattr(cd.session_listing, "default_rows", list)
    config = {"events": {"routes": {}}, "weside": {"circle_id": 5}}
    (world.app / ".weside" / "config.json").write_text(json.dumps(config))
    kept = []
    monkeypatch.setattr(cd.crew_commands.ep, "ensure", lambda root: kept.append(root) or "")
    versions = ["1.0"]
    monkeypatch.setattr(cd, "_installed", versions.copy)
    world.lay()
    done = []

    def run():
        done.append(cd.loop(world.app))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    wait_for((world.folder / "5.json").is_file)
    assert crew_circle.collector_runs(world.state)
    assert cd.main(["once", "--from", str(world.app)]) == 3
    assert "another collector" in capsys.readouterr().err
    # a change of the board does not wait for the minute
    world.ask("Q1", uid="u1", checkout=str(world.app))
    world.lay()
    wait_for(lambda: '"u1"' in (world.folder / "5.json").read_text())
    # an answer from weside takes effect here, and the document tells it; a turn that fails ends nothing
    turn, failed = crew_answers.Applier.turn, []

    def fails_once(self, board):
        if not failed:
            failed.append(1)
            raise RecursionError
        turn(self, board)

    monkeypatch.setattr(crew_answers.Applier, "turn", fails_once)
    entries, eid = world.folder / "5.entries", str(uuid.uuid4())
    entries.mkdir()
    machine = json.loads((world.folder / "5.json").read_text())["document_id"]
    (entries / f"{eid}.json").write_text(json.dumps(entry("u1", eid, machine)))
    wait_for((entries / f"{eid}.result.json").is_file)
    wait_for(lambda: '"answered_via": "weside"' in (world.folder / "5.json").read_text())
    # so does a command, and the document tells how far it got; the poller is kept alive beside it
    eid, now = str(uuid.uuid4()), datetime.now(timezone.utc)
    fields = {"command": "resume", "option": None, "client_command_id": str(uuid.uuid4())}
    order = {**entry("x", eid, machine), "kind": "command", "target": None, **fields}
    order.update(created_at=now.isoformat(), expires_in_s=600)
    order["expires_at"] = (now + timedelta(minutes=10)).isoformat()
    for gone in ("answer", "answered_from", "client_answer_id"):
        del order[gone]
    (entries / f"{eid}.json").write_text(json.dumps(order))
    wait_for((entries / f"{eid}.result.json").is_file)
    assert '"done"' in (entries / f"{eid}.result.json").read_text()
    wait_for(lambda: eid in (world.folder / "5.json").read_text())
    assert kept == [world.app]  # once a minute, not at every look
    versions[0] = "1.1"
    thread.join(20)
    assert done == [0] and not crew_circle.collector_runs(world.state)


def wait_for(true, seconds=20):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "not in time"
        time.sleep(0.02)


# --- not found, not known: it stays here -----------------------------------------------------------


@pytest.mark.parametrize("place", ["plain", "other", "gone"])
def test_a_name_no_session_of_the_circle_has_is_in_no_open_end(world, place):
    """The board line outlives its session, or its name: only its id or directory places it."""
    cwd = world.app.parent / "removed" if place == "gone" else getattr(world, place)
    line = {"name": "secret-name", "session_id": "ended", "cwd": str(cwd), "keys": ["ABC-1"]}
    world.lines.append({**line, "waiting_on": "coordinator", "since": at(9)})
    world.session("new-name", world.app, {"name": "old-name", "keys": ["ABC-2"]})
    world.stories = {"ABC-1": story(), "ABC-2": story()}
    red = pr(1, [ctx("test", conclusion="FAILURE", done=at(20))], title="fix(ABC-1): x")
    world.github[0] = world.repo_doc("acme/app", red)
    moves = [{"key": k, "to": "in_progress", "ts": at(99)} for k in world.stories]
    jsonl(world.state / "board-transitions.jsonl", moves)
    world.ask("Q1", session="secret-name")  # from before the log kept a place
    docs = world.write()
    assert "secret-name" not in json.dumps(docs[5])
    ends = items(docs[5], "open_end")
    assert ends["red:change_request:acme/app#1"]["facts"]["holder"] is None
    # a line under an old name is placed by its session
    assert ends["waiting:work_item:ABC-2"]["facts"]["holder"] == "old-name"


def test_a_failed_listing_names_nobody_new(world, monkeypatch):
    world.session("Ada", world.app, {"keys": ["ABC-1"]})
    world.session("lab-build", world.other, {"keys": ["ABC-2"]})
    world.session("wanderer", world.plain, {"keys": ["ABC-3"]})
    world.stories = {f"ABC-{n}": story() for n in (1, 2, 3)}
    moves = [{"key": k, "to": "in_progress", "ts": at(99)} for k in world.stories]
    jsonl(world.state / "board-transitions.jsonl", moves)
    first = world.write()[5]
    break_sessions(world, monkeypatch)
    cd.write(world.folder, world.app, UNTIL + timedelta(minutes=1), cd.Log(), cache=world.cache)
    second = json.loads((world.folder / "5.json").read_text())
    assert second["items"] == first["items"]
    holders = {i["facts"]["holder"] for i in items(second, "open_end").values()}
    assert holders == {"Ada", None}


@pytest.mark.parametrize(
    "line",
    [
        {"session_id": "ended", "cwd": "other"},
        {"session_id": "ended", "cwd": "plain"},
        {"session_id": "ended"},
        {"cwd": "other"},
    ],
)
def test_a_namesakes_line_from_another_circle_stays_there(world, line):
    world.session("chat", world.app)
    cwd = {"cwd": str(getattr(world, line["cwd"]))} if "cwd" in line else {}
    world.lines.append({"name": "chat", "now": "secret", "keys": ["SEC-1"], **line, **cwd})
    world.lines[-1].update(waiting_on="human", since=at(9), updated_at=at(9))
    raw = json.dumps(world.write()[5])
    assert "secret" not in raw and "SEC-1" not in raw
    facts = items(json.loads(raw), "session")["sid-chat"]["facts"]
    assert facts["waiting_on"] is None and facts["said_at"] is None


def test_a_restarted_session_keeps_its_own_line(world):
    world.session("chat", world.app)
    line = {"name": "chat", "session_id": "ended", "cwd": str(world.app), "now": "goes on"}
    world.lines.append(line)
    [chat] = items(world.write()[5], "session").values()
    assert chat["text"]["doing"] == "goes on"


@pytest.mark.parametrize("title, branch", [("fix(ABC-99): new", "b"), ("chore: x", "ABC-99-x")])
def test_an_earlier_answer_counts_for_the_same_title_only(world, title, branch):
    """The last document knew a PR without a ticket; now it names one the snapshot does not have."""
    world.stories = {"ABC-1": story()}

    def lay(title, branch):
        red = pr(1, [ctx("test", conclusion="FAILURE", done=at(20))], title=title)
        red.update(headRefName=branch, labels={"nodes": []})
        world.github[0] = world.repo_doc("acme/app", red)

    lay("chore: x", "b")
    assert items(world.write()[5], "change_request")["acme/app#1"]["text"]["title"] == "chore: x"
    lay(title, branch)
    doc = world.write(1)[5]
    held = [i for i in doc["items"] if i["key"].endswith("acme/app#1")]
    assert len(held) == 2 and all(i["facts"]["title_withheld"] for i in held)
    assert title not in json.dumps(doc)


def test_a_lower_case_key_of_a_known_project_is_a_name(world):
    world.stories = {"ABC-2": story()}
    prs = [pr(n, [ctx("test")], title="fix(ABC-2): x") for n in (1, 2, 3)]
    for one, branch in zip(prs, ("fix/abc-77-hole", "fix/abc-2-phase-2", "ABC-2")):
        one.update(headRefName=branch, labels={"nodes": []})
    prs[2]["title"] = "fix(ABC-2): after abc-77"
    world.github[0] = world.repo_doc("acme/app", *prs)
    got = items(world.write()[5], "change_request")
    held = {k: (i["facts"]["title_withheld"], i["facts"]["keys"]) for k, i in got.items()}
    assert held == {
        "acme/app#1": (True, ["ABC-2", "ABC-77"]),
        "acme/app#2": (False, ["ABC-2"]),
        "acme/app#3": (True, ["ABC-2", "ABC-77"]),
    }


@pytest.mark.parametrize(
    "labels, held",
    [
        (["Security "], True),
        ([{"name": "x"}], None),
        ("security", None),
        (None, None),
        ([], False),
    ],
)
def test_a_label_nobody_can_read_is_not_known(labels, held):
    assert cd.security(labels) is held


def test_a_full_page_of_labels_may_hide_one(world):
    one = pr(1, [ctx("test")], title="chore: x")
    one["labels"] = {"nodes": [{"name": f"l{n}"} for n in range(100)]}
    world.github[0] = world.repo_doc("acme/app", one)
    [change] = items(world.write()[5], "change_request").values()
    assert change["facts"]["title_withheld"] is True


def test_a_key_is_redacted_and_names_no_host(world):
    git(world.app, "remote", "set-url", "origin", "ssh://git.internal.example/app.git")
    world.session(f"w-{TOKEN}", world.app, {"waiting_on": "human", "since": at(9)})
    world.session(f"v-{TOKEN}", world.app, {"waiting_on": "human", "since": at(9)})
    world.ask("Q1", uid="u1", checkout=str(world.app))
    world.ask("Q2")
    doc = world.write()[5]
    raw = json.dumps(doc)
    assert TOKEN not in raw and "git.internal" not in raw
    waits = [i for i in items(doc, "open_end").values() if i["facts"]["end_kind"] == "session"]
    assert len({i["key"] for i in waits}) == 2
    assert set(items(doc, "question")) > {"u1"}


def test_a_dead_workers_row_carries_no_path(world, monkeypatch):
    row = {"name": "ABC-7-build", "end": "limit", "alive": False}
    row["resume"] = f"cd {world.app} && we-worker ABC-7-build --here --bg --resume sid"
    monkeypatch.setattr(cd.worker_supervisor, "status_records", lambda *_a: [row])
    monkeypatch.setattr(cd.ci_state, "RED_ENDS", ("limit",))
    world.agents.append({"name": "ABC-7-build", "sessionId": "w", "pid": 0, "cwd": str(world.app)})
    doc = world.write()[5]
    end = items(doc, "open_end")["red:worker:ABC-7-build"]
    assert end["text"]["title"] == "limit" and end["facts"]["holder"] == "ABC-7-build"
    assert str(world.app) not in json.dumps(doc)


def test_a_state_text_leaves_with_its_circle_and_through_todays_redaction(world, monkeypatch):
    texts = world.state / "member-state"
    texts.mkdir()

    def write_text(place, text="t"):
        doc = {"text": text, "written_at": at(9), "session_id": "s", "checkout": str(place)}
        (texts / "ada.json").write_text(json.dumps(doc))

    write_text(world.app, "word one")
    world.write()
    write_text(world.app.parent / "removed", "from elsewhere")
    monkeypatch.setattr(cd, "redact", lambda s: s.replace("word", "[REDACTED]"))
    [kept] = items(world.write(1)[5], "member_state").values()
    assert kept["text"]["state_text"] == "[REDACTED] one"
    # a text from a place nobody can tell now changed nothing in the circle that had one
    # the repo takes its circle back: the text goes with the sessions and questions
    write_text(world.app)
    name(world.app, None)
    assert not items(world.write(3)[5], "member_state")


def test_another_users_cache_is_not_read(world, monkeypatch):
    world.github[0] = world.repo_doc("acme/app", pr(1, [ctx("test")]))
    monkeypatch.setattr(cd.ci_source.os, "getuid", lambda: 4242)
    doc = world.write()[5]
    assert not items(doc, "change_request")
    assert doc["sources"]["github acme/app"]["gap"] == "missing"


def test_a_question_without_a_place_waits_for_its_session(world, capsys):
    """The listing failed while it was asked: in no document until one names the asker, then for
    good, also when the session moves on or ends."""
    world.ask("Q1", minutes=1, uid="u1", checkout=None, asked_in="sid-late")

    def where(minutes):
        docs = world.write(minutes)
        ends = {c for c, d in docs.items() if items(d, "open_end")}
        found = {c for c, d in docs.items() if items(d, "question")}
        assert ends == found
        return found

    assert where(0) == set()
    assert "Q1: nobody can tell where it was asked" in capsys.readouterr().err
    world.session("late", world.site)
    assert where(1) == {5}
    world.agents[0]["cwd"] = str(world.plain)
    assert where(2) == {5}
    world.agents.clear()
    assert where(9) == {5}


# --- one bad source, one bad run --------------------------------------------------------------------


def test_what_the_board_tells_of_a_parked_story_stays_while_it_is_not_read(world, monkeypatch):
    world.parked = {"ABC-1": story(status="ON_HOLD")}
    moved = {"key": "ABC-1", "to": "on_hold", "ts": at(50), "reopen": "vendor answers"}
    jsonl(world.state / "board-transitions.jsonl", [moved])
    first = items(world.write()[5], "work_item")
    break_board(world, monkeypatch)
    assert items(world.write(1, lay=False)[5], "work_item") == first
    # a torn log of escalations is the same source, and ends nothing
    world.lay()
    (world.state / "board-escalations.jsonl").write_bytes(b'{"id": "\xc3')
    assert world.write(2, lay=False)[5]["sources"]["board"]["gap"] == "failed"


def test_a_wait_on_ci_is_not_idle_while_github_is_not_read(world, monkeypatch):
    kind = ["waiting:ci"]
    world.session("Ada", world.app)
    monkeypatch.setattr(
        cd.Run, "activity", lambda _s: {"sid-Ada": {"kind": kind[0], "since": None}}
    )

    def activity(minutes):
        [ada] = items(world.write(minutes)[5], "session").values()
        return ada["facts"]["activity"]

    assert activity(0) == "waiting:ci"
    kind[0] = "idle"
    fresh, world.github[0] = world.github[0], {"repo": "acme/app", "gap": "gh: down"}
    assert [activity(1), activity(2)] == [None, None]
    world.github[0] = fresh
    assert activity(3) == "idle"


def test_a_pattern_with_a_group_still_gives_whole_keys(world):
    crew = {**CREW, "naming": {"key": r"(ABC|DEF)-(\d+)"}}
    (world.app / ".weside" / "crew.json").write_text(json.dumps(crew))
    world.stories = {"ABC-7": story()}
    one = pr(1, [ctx("test")], title="ABC-7 fix")
    one.update(headRefName="ABC-7-fix", labels={"nodes": []})
    world.github[0] = world.repo_doc("acme/app", one)
    [change] = items(world.write()[5], "change_request").values()
    assert change["facts"]["keys"] == ["ABC-7"] and change["text"]["title"] == "ABC-7 fix"


def test_a_broken_crew_file_never_turns_to_another_crews_folder(world, monkeypatch, capsys):
    """`state_dir` stands in the crew file: unreadable, it is not the default one."""
    monkeypatch.delenv("WE_STATE_DIR")
    crew = {**CREW, "state_dir": str(world.state)}
    (world.app / ".weside" / "crew.json").write_text(json.dumps(crew))
    assert cd._folder(world.app) == world.folder
    (world.app / ".weside" / "crew.json").write_text("{")
    assert cd.main(["once", "--from", str(world.app)]) == 3
    assert "crew.json" in capsys.readouterr().err


def test_a_look_at_the_lock_does_not_stop_a_collector(world):
    world.folder.mkdir()
    path = world.folder / crew_circle.LOCK
    path.touch()
    look = path.open()
    cd.fcntl.flock(look, cd.fcntl.LOCK_SH)
    threading.Timer(0.3, look.close).start()
    with cd.lock(world.folder):
        pass


@pytest.mark.parametrize(
    "line", [{"cwd": "other"}, {"cwd": "plain"}, {"cwd": "gone"}, {"cwd": None}]
)
def test_a_line_that_changed_hands_says_nothing_of_the_old_circle(world, line):
    """The new session's id stands on it already; only the directory tells who wrote it."""
    where = {"gone": world.app.parent / "removed", None: None}
    cwd = where[line["cwd"]] if line["cwd"] in where else getattr(world, line["cwd"])
    world.session("chat", world.app, {"now": "secret", "keys": ["SEC-1"], "cwd": cwd and str(cwd)})
    world.lines[0].update(waiting_on="human", since=at(9), topic="secret")
    docs = world.write()
    assert "secret" not in json.dumps(docs) and "SEC-1" not in json.dumps(docs)
    assert items(docs[5], "session")["sid-chat"]["facts"]["waiting_on"] is None
    assert not any(items(d, "open_end") for d in docs.values())


def test_a_line_that_says_no_place_is_nobodys(world):
    world.session("chat", world.app)
    world.lines.append({"name": "chat", "now": "secret", "waiting_on": "human", "since": at(9)})
    doc = world.write()[5]
    assert "secret" not in json.dumps(doc) and not items(doc, "open_end")
    assert names(doc) == {"chat"}


def test_a_late_listing_places_no_question(world):
    """A session resumed the next day may stand in another repo."""
    world.ask("Q1", minutes=6, uid="u1", checkout=None, asked_in="sid-late")
    world.ask("Q2", minutes=4, uid="u2", checkout=None, asked_in="sid-late")
    world.session("late", world.site)
    docs = world.write()
    assert set(items(docs[5], "question")) == {"u2"}


def test_a_question_leaves_with_its_repo(world):
    world.ask("Q1", uid="u1", checkout=str(world.site))
    assert items(world.write()[5], "question")
    world.list_repos(world.app)
    assert not any(items(d, "question") for d in world.write(1).values())


def test_a_git_hooks_variables_place_nothing(world, monkeypatch):
    """`GIT_DIR` makes every repo git is asked about answer for the one it names."""
    world.lay()
    monkeypatch.setenv("GIT_DIR", str(world.site / ".git"))
    seen = []
    monkeypatch.setattr(cd, "once", lambda _cwd: seen.append(os.environ.get("GIT_DIR")) or 0)
    assert cd.main(["once", "--from", str(world.app)]) == 0 and seen == [None]


def test_a_circle_given_later_takes_no_question_from_a_place_without_one(world):
    """Its log line says where it was asked, or that nobody knew; only an older one says nothing."""
    name(world.app, None)
    world.ask("Q1", uid="u1", checkout=str(world.plain))
    world.ask("Q2", uid="u2", checkout=None)
    world.ask("Q3")
    assert not any(items(d, "question") for d in world.write().values())
    name(world.app, 5)
    got = items(world.write(1)[5], "question").values()
    assert [i["facts"]["question_id"] for i in got] == ["Q3"]


# --- the load --------------------------------------------------------------------------------------

LOAD_SOURCES = {"load_machine", "load_accounts"}
PRINTED = {
    "quota": {"ratio": 1.94, "window": "7d", "age_s": 120, "why": "words of a tool"},
    "pod": {
        "ratio": 0.93,
        "sessions": 14,
        "max_sessions": 15,
        "age_s": 0,
        "memory_used_bytes": 30,
        "memory_usable_bytes": 32,
        "memory_reserved_bytes": 7,
        "cpu_limit_cores": 16.0,
        "cpu_usage_usec": 5_000_000,
        "host": "box-1.example.org",
    },
    "resets": [{"name": "account 1", "at": at(-60)}],
}


@pytest.fixture
def loaded(world, tmp_path, monkeypatch):
    """The world whose crew measures; `measure(printed, minutes)` is one run of its command."""
    tools = tmp_path / "tools"
    tools.mkdir()
    payload = json.loads(json.dumps(PAYLOAD))
    payload["accounts"][1].update(disabled=True, storeFetchedAt=at(90))
    fake_cswap(tools, payload=payload)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    world.payload = lambda doc: fake_cswap(tools, payload=doc)
    script = tmp_path / "measure.sh"
    set_command(world, f"sh {script}")

    def measure(printed=PRINTED, minutes=0.0):
        text = printed if isinstance(printed, str) else f"echo '{json.dumps(printed)}'"
        script.write_text(text + "\n")
        now = (UNTIL + timedelta(minutes=minutes)).timestamp()
        monkeypatch.setattr(cd.limits, "clock", lambda: now)
        return cd.limits.measure(world.app / ".weside" / "crew.json")

    world.measure = measure
    return world


def set_command(world, command) -> None:
    crew = {**CREW, "board": {**CREW["board"], "limits_command": command}}
    (world.app / ".weside" / "crew.json").write_text(json.dumps(crew))


def test_the_load_leaves_as_numbers_times_and_two_flags(loaded):
    """AC 8, 9: an account is its number; one held out of use keeps its time and loses its shares."""
    loaded.measure()
    doc = loaded.write(1)[5]
    assert doc["load"] == {
        "value": 1.94,
        "bound_by": "accounts",
        "machine": {
            "ratio": 0.93,
            "memory_used_bytes": 30,
            "memory_usable_bytes": 32,
            "memory_reserved_bytes": 7,
            "cpu_used_cores": None,
            "cpu_limit_cores": 16.0,
            "cpu_gap": "first_reading",
            "sessions": 14,
            "sessions_max": 15,
        },
        "accounts": {
            "ratio": 1.94,
            "window_hours": 168,
            "items": [
                {
                    "number": 1,
                    "active": True,
                    "enabled": True,
                    "measured_at": at(2),
                    "windows": [
                        {
                            "hours": 5,
                            "used_percent": 40.0,
                            "resets_at": at(-120),
                            "line_percent": 80.0,
                        },
                        {
                            "hours": 168,
                            "used_percent": 70.0,
                            "resets_at": "2026-04-05T10:00:00Z",
                            "line_percent": None,
                        },
                    ],
                },
                {
                    "number": 2,
                    "active": False,
                    "enabled": False,
                    "measured_at": at(90),
                    "windows": [],
                },
            ],
        },
    }
    read = {"read": True, "gap": None}
    assert {n: s for n, s in doc["sources"].items() if n in LOAD_SOURCES} == {
        "load_machine": {"collected_at": at(0), "every_s": 120, **read},
        "load_accounts": {"collected_at": at(2), "every_s": 600, **read},
    }
    for hidden in ("dev", "token_expired", "words of a tool", "box-1", "Max 5x", "one@"):
        assert hidden not in json.dumps([doc["load"], doc["sources"]]), hidden


def test_the_load_is_in_the_home_circles_document_alone_and_moves_with_it(loaded):
    """AC 5, and the crew that moves: the old document lives on without a load."""
    loaded.measure()
    assert loaded.write()[5]["load"]
    name(loaded.app, 7)
    docs = loaded.write(1)
    assert docs[7]["load"] and set(docs[7]["sources"]) >= LOAD_SOURCES
    assert docs[5]["load"] is None and not LOAD_SOURCES & set(docs[5]["sources"])
    set_command(loaded, None)
    doc = loaded.write(2)[7]
    assert doc["load"] is None and not LOAD_SOURCES & set(doc["sources"])


@pytest.mark.parametrize(
    ("printed", "accounts", "machine"),
    [
        ("exit 1", "failed", "failed"),
        ("echo nonsense", "failed", "failed"),
        ("sleep 60", "failed", "failed"),
        ({**PRINTED, "pod": {**PRINTED["pod"], "cpu_usage_usec": 10**400}}, "failed", "failed"),
        ({**PRINTED, "resets": [{"name": "\ud800"}]}, "failed", "failed"),
        ({**PRINTED, "pod": {"ratio": 1e308}}, None, "not_measured"),
        ({"quota": 3, "pod": {"ratio": "much", "code": "words"}}, "not_measured", "not_measured"),
        ({**PRINTED, "quota": {"ratio": None, "code": "stale"}}, "stale", None),
        ({**PRINTED, "quota": {"ratio": 0.4, "age_s": 4000}}, "stale", None),
        ({**PRINTED, "quota": {"ratio": None, "code": "warming_up"}}, "warming_up", None),
        ({**PRINTED, "pod": {"ratio": None, "code": "failed"}}, None, "failed"),
    ],
)
def test_a_part_without_a_number_says_why(loaded, monkeypatch, printed, accounts, machine):
    """AC 10: a reason of the closed list, no old value, and the number never of one part alone."""
    monkeypatch.setattr(cd.limits, "TIMEOUT_S", 1)
    loaded.measure()
    first = loaded.write()[5]
    loaded.measure(printed, 2)
    assert not list(loaded.folder.glob(".measured.json.*"))
    doc = loaded.write(2)[5]
    load, sources = doc["load"], doc["sources"]
    assert (load["value"], load["bound_by"]) == (None, None)
    for part, gap in (("accounts", accounts), ("machine", machine)):
        source = sources[f"load_{part}"]
        assert (source["gap"], source["read"]) == (gap, gap in (None, "warming_up")), part
        assert (load[part] is None) is not source["read"], part
    if machine == "failed":
        assert sources["load_machine"]["collected_at"] == at(0)  # when it was last read
    if accounts == "warming_up":
        assert load["accounts"]["ratio"] is None
        assert load["accounts"]["items"] == first["load"]["accounts"]["items"]


@pytest.mark.parametrize("breaks", ["reading", "list"])
def test_no_ratio_without_the_accounts_behind_it(loaded, breaks):
    """An enabled account nobody has read, and a listing that fails beside a sound ratio."""
    payload = json.loads(json.dumps(PAYLOAD))
    if breaks == "reading":
        del payload["accounts"][1]["storeFetchedAt"], payload["accounts"][1]["storeAgeSeconds"]
    else:
        payload["storeOnly"] = False
    loaded.payload(payload)
    loaded.measure()
    doc = loaded.write()[5]
    assert doc["load"]["accounts"] is None and doc["load"]["value"] is None
    want = "not_measured" if breaks == "reading" else "failed"
    assert doc["sources"]["load_accounts"]["gap"] == want


def test_a_load_is_no_change_of_the_document(loaded):
    first = loaded.write()[5]  # nothing measured yet: said, not taken for "no command"
    assert first["load"]["machine"] is None
    assert first["sources"]["load_machine"]["gap"] == "not_measured"
    loaded.measure()
    second = loaded.write(1)[5]
    assert second["load"]["value"] == 1.94 and second["revision"] == first["revision"]


@pytest.mark.parametrize(
    "broken",
    [
        "[" * 200_000 + "]" * 200_000,
        {"at": 10**400},
        {"cpu": {"at": 10**400, "usage_usec": 1}},
        {"accounts": ["x"]},
        {"accounts_gap": [[]]},
    ],
    ids=["deep", "at", "cpu", "accounts", "gap"],
)
def test_a_broken_result_costs_no_document_and_is_replaced(loaded, broken):
    loaded.measure()
    path = loaded.folder / cd.limits.RESULT
    if isinstance(broken, dict):
        broken = json.dumps({**json.loads(path.read_text()), **broken})
    path.write_text(broken)
    load = loaded.write(2)[5]["load"]
    assert load["machine"] is None and load["accounts"] is None
    loaded.measure(minutes=3)
    assert loaded.write(3)[5]["load"]["value"] == 1.94


def test_a_value_outside_every_reading_is_not_read_and_a_list_is_cut(loaded):
    loaded.measure({**PRINTED, "pod": {**PRINTED["pod"], "memory_used_bytes": 1e308}})
    found = cd.limits.last(loaded.app / ".weside" / "crew.json")
    one = found["accounts"][0]
    one["windows"] = [{**one["windows"][0], "used_percent": 1e9}] * 9
    load, _sources = cd.load_of({**found, "accounts": [one] * 60}, UNTIL)
    assert load["machine"]["memory_used_bytes"] is None and load["machine"]["ratio"] == 0.93
    items = load["accounts"]["items"]
    assert (len(items), len(items[0]["windows"])) == (50, 4)
    assert items[0]["windows"][0]["used_percent"] is None


def test_a_broken_crew_file_keeps_the_last_load(loaded):
    """Null would say that the crew has no command."""
    loaded.measure()
    first = loaded.write()[5]
    (loaded.app / ".weside" / "crew.json").write_text('{"version": 2, "members": 3}')
    second = loaded.write(1, lay=False)[5]
    assert second["load"] == first["load"] and second["load"]["value"] == 1.94
    assert {second["sources"][n]["gap"] for n in LOAD_SOURCES} == {"failed"}


def test_a_hanging_command_never_holds_the_document(loaded, monkeypatch, capsys):
    """AC 10 in the running collector; `once` waits for the measurement."""
    monkeypatch.setattr(cd, "POLL_S", 0.01)
    monkeypatch.setattr(cd, "EVERY_S", 0.2)
    monkeypatch.setattr(cd.session_listing, "default_rows", list)
    monkeypatch.setattr(cd.limits, "TIMEOUT_S", 3)
    versions = ["1.0"]
    monkeypatch.setattr(cd, "_installed", versions.copy)
    monkeypatch.setattr(cd.limits, "FRESH_S", 0)  # one after the other: one runs when it ends
    pid = loaded.state / "pid"
    set_command(loaded, f"sh -c 'echo $$ > {pid}; exec sleep 60'")
    loaded.lay()
    thread = threading.Thread(target=cd.loop, args=(loaded.app,), daemon=True)
    thread.start()

    def gap():
        path = loaded.folder / "5.json"
        doc = json.loads(path.read_text()) if path.is_file() else {"sources": {}}
        return (doc["sources"].get("load_machine") or {}).get("gap")

    wait_for(gap)
    assert gap() == "not_measured"  # written while the command still ran
    wait_for(lambda: gap() == "failed")
    versions[0] = "1.1"
    thread.join(20)
    assert not thread.is_alive()
    with pytest.raises(ProcessLookupError):  # no command outlives the collector
        os.kill(int(pid.read_text()), 0)
    (loaded.folder / cd.limits.RESULT).unlink()
    set_command(loaded, f"echo '{json.dumps(PRINTED)}'")
    assert cd.main(["once", "--from", str(loaded.app)]) == 0
    assert json.loads((loaded.folder / "5.json").read_text())["load"]["machine"]["ratio"] == 0.93


def test_a_crew_repo_without_a_circle_measures_nothing(loaded):
    name(loaded.app, None)
    name(loaded.site, None)
    assert cd.main(["once", "--from", str(loaded.app)]) == 0
    assert not loaded.folder.exists()


# --- the load target -------------------------------------------------------------------------------

SAFE = {
    "memory_bytes": 16,
    "cpu_share": 0.5,
    "memory_window_s": 1800,
    "cpu_window_s": 1800,
    "settle_s": 300,
}


def safe_printed(anon=8, usage=0) -> dict:
    pod = {**PRINTED["pod"], "safe": SAFE, "anon_bytes": anon, "cpu_usage_usec": usage}
    return {**PRINTED, "pod": pod}


@pytest.fixture
def steered(loaded, tmp_path, monkeypatch):
    monkeypatch.setattr(cd.load_target, "state_dir", lambda: tmp_path / "machine")
    return loaded


def test_a_machine_that_still_measures_says_its_target_and_no_state(steered):
    steered.measure(safe_printed())
    doc = steered.write(0)[5]
    assert doc["load"]["target_percent"] == 65 and doc["load"]["state"] is None
    assert doc["load"]["machine"]["safe"] is None
    assert doc["sources"]["load_machine"]["gap"] == "warming_up"


def test_the_document_carries_target_state_and_the_safe_shares(steered):
    for minute in range(7):
        steered.measure(safe_printed(usage=minute * 60 * 2_000_000), minute)
    cd.load_target.set_target(40)
    doc = steered.write(6)[5]
    assert (doc["load"]["target_percent"], doc["load"]["state"]) == (40, "above")
    assert doc["load"]["machine"]["safe"] == {
        "percent": 50,
        "tightest": "memory",
        "window_minutes": 30,
        "memory": {"percent": 50, "used": 8, "limit": 16},
        "cpu": {"percent": 25, "used": 2.0, "limit": 8.0},
    }
    assert doc["load"]["machine"]["ratio"] == 0.93 and doc["load"]["value"] == 1.94
    assert doc["sources"]["load_machine"] == {
        "collected_at": at(-6),
        "every_s": 120,
        "read": True,
        "gap": None,
    }


def test_the_machines_gap_comes_from_the_safe_shares_not_from_the_ratio(steered):
    for minute in range(7):
        printed = safe_printed()
        printed["pod"] = {**printed["pod"], "ratio": None, "why": "no memory limit"}
        steered.measure(printed, minute)
    doc = steered.write(6)[5]
    assert doc["sources"]["load_machine"]["gap"] is None
    assert doc["load"]["machine"]["safe"]["percent"] == 50


def test_the_target_is_written_also_when_the_measurement_failed(steered):
    steered.measure(safe_printed())
    steered.measure("exit 1", 2)
    cd.load_target.set_target(40)
    doc = steered.write(2)[5]
    assert doc["load"]["target_percent"] == 40 and doc["load"]["state"] is None
    assert doc["load"]["machine"] is None


def test_a_crew_whose_command_prints_no_safe_reports_no_target(steered):
    steered.measure(safe_printed())
    steered.measure(PRINTED, 2)
    load = steered.write(2)[5]["load"]
    assert "target_percent" not in load and "state" not in load
    assert "safe" not in load["machine"]


def test_whether_the_crew_takes_a_target_is_no_until_its_command_told(steered):
    takes = lambda: cd.takes_target(steered.app)  # noqa: E731
    assert takes() is None  # not measured yet
    steered.measure("exit 1")
    assert takes() is None  # failing, and it never told
    steered.measure(PRINTED, 2)
    assert takes() is False
    steered.measure(safe_printed(), 4)
    assert takes() is True
    steered.measure("exit 1", 6)
    assert takes() is True
    set_command(steered, None)
    assert takes() is False
