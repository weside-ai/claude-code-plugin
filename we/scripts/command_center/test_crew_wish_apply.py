"""crew_wishes.py: a wish becomes one move, one comment, one row and one result, wherever the helper
stops; by the rules a session meets; and the token stays with the helper. The ticketing system is
`test_ticket_rest.Server`: a file, so a helper in its own process meets the same one."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import board as boardlib  # noqa: E402
import crew_answers as ca  # noqa: E402
import crew_commands as cc  # noqa: E402
import crew_wishes as cw  # noqa: E402
import test_board  # noqa: E402
import ticket_rest as tr  # noqa: E402
import ticket_snapshot as ts  # noqa: E402
from test_ticket_rest import ACCOUNT, ADDRESS, KEY, TOKEN, Server  # noqa: E402

MACHINE, CIRCLE = "machine-0001", 5
WEEK = 7 * 86400
CREW = {
    "version": 2,
    "roles": {"product": "pat", "coordinator": "ada", "architecture": "bo"},
    "members": {
        "pat": {"name": "Pat"},
        "ada": {"name": "Ada"},
        "bo": {"name": "Bo", "components": ["Shop"]},
        "cy": {"name": "Cy"},
    },
    "human": {"name": "Hal"},
    "risk": {"command": "scripts/risk"},
}
NAMES = {
    "backlog": "Backlog",
    "selected": "Selected for Development",
    "in_progress": "In Progress",
    "on_hold": "On Hold",
    "done": "Done",
}


class DiedError(BaseException):
    """The helper is gone: no `except Exception` on the way sees it."""


def git(path, *args) -> str:
    argv = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args]
    return subprocess.run(argv, cwd=path, check=True, capture_output=True, text=True).stdout


def stamp(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


class World:
    """A crew's main checkout with its remote, its state directory and a ticketing system."""

    def __init__(self, tmp: Path, crew=None, plans=True):
        tmp.mkdir(exist_ok=True)
        self.tmp, self.root, self.state = tmp, tmp / "work", tmp / "state"
        self.folder, self.board = self.state / "crew", self.state / "board.json"
        self.entries = self.folder / f"{CIRCLE}.entries"
        self.entries.mkdir(parents=True)
        self.board.write_text("{}")
        self.root.mkdir()
        (self.root / ".weside").mkdir()
        self.crew(crew or CREW)
        config = {"weside": {"circle_id": CIRCLE}, "ticketing": {"project_key": "PROJ"}}
        (self.root / ".weside" / "config.json").write_text(json.dumps(config))
        git(self.root, "init", "-q", "-b", "main")
        if plans:
            self.plans()
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", tmp / "r"], check=True)
            git(self.root, "remote", "add", "origin", str(tmp / "r"))
            self.merge()
        self.server = Server(tmp / "server.json")
        self.server.issue()
        self.tickets = tr.Tickets(ADDRESS, ACCOUNT, TOKEN, self.server)
        self.ahead = 0.0
        self.log: list = []

    def crew(self, doc) -> None:
        (self.root / ".weside" / "crew.json").write_text(json.dumps(doc))

    def plans(self) -> None:
        self.docs = self.root / "docs" / "plans"
        self.docs.mkdir(parents=True)
        gate = test_board.GATE_PLANS
        (self.docs / "PROJ-1-epic.md").write_text((gate / "PROJ-1-epic.md").read_text())
        story = (gate / "green.md").read_text().replace("[receipt]", "[`ci`: `tests/test_x.py`]")
        (self.docs / f"{KEY}-story.md").write_text(story)
        (self.root / "scripts").mkdir()
        self.risk("echo T0")

    def risk(self, body) -> None:
        (self.root / "scripts" / "risk").write_text(f"#!/bin/sh\n{body}\n")
        (self.root / "scripts" / "risk").chmod(0o755)

    def merge(self) -> None:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "x", "--allow-empty")
        git(self.root, "push", "-q", "origin", "HEAD:main")

    def clock(self) -> float:
        return time.time() + self.ahead

    def lay(self, act="park", start="backlog", text="after the review", by="Ada", **more) -> Path:
        """An entry as the carrier writes it."""
        eid, now = str(uuid.uuid4()), time.time()
        doc = {
            "document_id": MACHINE,
            "moved_at": None,
            "entry_id": eid,
            "kind": "wish",
            "target": {"kind": "work_item", "key": KEY},
            "text": text if act == "park" else None,
            "author": {"role": "creator", "through": by},
            "created_at": stamp(now),
            "expires_at": stamp(now + WEEK),
            "expires_in_s": WEEK,
            "act": act,
            "from_state": start,
            **more,
        }
        file = self.entries / f"{eid}.json"
        file.write_text(json.dumps(doc))
        return file

    # the helper, in this process

    def helper(self) -> cw.Carrier:
        return cw.Carrier(self.folder, self.board, self.root, self.tickets, self.clock)

    def run(self, file):
        """One helper for the wish; what it ends with."""
        self.helper().apply(file, MACHINE)
        return self.result(file)

    def result(self, file):
        mark = cc._json(cw.wish_file(file)) or {}
        found = mark.get("result"), mark.get("detail"), mark.get("detail_state")
        return found if found[0] else None

    def rows(self) -> list:
        return boardlib.StateDir(self.board).transitions()

    def add_row(self, **row) -> None:
        boardlib.StateDir(self.board).append_transition({"key": KEY, "by": "a-session", **row})

    def snapshot(self, status="Backlog", **sections) -> None:
        now = datetime.now(timezone.utc)
        parts = {"parked": {}, "epics": {}, **sections}
        ts.write(self.board, {KEY: {"status": status}}, now, begun=now, **parts)

    def shown(self) -> dict:
        """Section → the status the snapshot gives the story."""
        doc = json.loads(ts.path_for(self.board).read_text())
        return {s: doc[s][KEY]["status"] for s in ts.SECTIONS if KEY in doc.get(s, {})}

    # the collector, with helpers of their own

    def access(self, command=None, **more) -> Path:
        path = Path.home() / ".weside" / "crew" / "ticket-access.json"
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        own = {
            "folder": os.path.realpath(self.root),
            "address": ADDRESS,
            "account": ACCOUNT,
            "command": command or [sys.executable, str(self.vault()), "--"],
            "variable": "TICKET_TOKEN",
        }
        path.write_text(json.dumps([{**own, **more}]))
        path.chmod(0o600)
        return path

    def vault(self) -> Path:
        """The command of the access file: exits while the file `locked` is there, else sets the
        token and runs the helper, with the scripted ticketing system in place of the network."""
        path = self.tmp / "vault.py"
        path.write_text(
            f"import json, os, sys, time\n"
            f"tmp = {str(self.tmp)!r}\n"
            f"with open(tmp + '/started', 'a') as fh: fh.write(json.dumps(sys.argv) + '\\n')\n"
            f"if os.path.exists(tmp + '/locked'): sys.exit(3)\n"
            f"os.environ.update(TICKET_TOKEN={TOKEN!r}, VAULT_SESSION='other')\n"
            f"sys.path[:0] = {[*sys.path, str(HERE), str(HERE.parent)]!r}\n"
            f"import crew_wishes, test_ticket_rest\n"
            f"server = test_ticket_rest.Server(test_ticket_rest.Path(tmp + '/server.json'))\n"
            f"def call(req, timeout=None):\n"
            f"    while os.path.exists(tmp + '/slow') and '/transitions' in req.full_url:\n"
            f"        open(tmp + '/reached', 'w').close(); time.sleep(0.05)\n"
            f"    return server(req, timeout)\n"
            f"sys.exit(crew_wishes.main(sys.argv[4:], call))\n"
        )
        return path

    def started(self, verb="") -> list:
        path = self.tmp / "started"
        lines = path.read_text().splitlines() if path.exists() else []
        return [a for a in map(json.loads, lines) if verb in a[4:5] or not verb]

    def collector(self) -> None:
        commands = cc.Commands(self.folder, self.root, self.log.append, clock=self.clock)
        self.wishes = cw.Wishes(commands)
        self.applier = ca.Applier(
            self.folder,
            self.log.append,
            clock=self.clock,
            home=lambda: CIRCLE,
            commands=commands,
            wishes=self.wishes,
        )

    def turn(self, until=lambda: False, seconds=20) -> None:
        """Turns of the collector until `until`, else until no helper runs."""
        end = time.time() + seconds
        while time.time() < end:
            self.applier.turn(self.board)
            if until() or (until.__name__ == "<lambda>" and not self.wishes.busy()):
                return
            time.sleep(0.02)
        raise AssertionError(f"not in time: {self.log}")

    def ends(self, file) -> tuple:
        """The result file the collector lays beside the entry."""
        path = file.with_name(f"{file.stem}.result.json")

        def there():
            return path.exists()

        self.turn(there)
        got = json.loads(path.read_text())
        return got["result"], got["detail"], got.get("detail_state")

    def state_file(self) -> dict:
        return cw.state_of_access(self.folder)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("a test reached for the network")

    monkeypatch.setattr("socket.create_connection", refuse)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    for name in ("WE_HUMAN", "WE_ROLE", "WE_ROLE_ID"):  # as in the helper's own environment
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(ca.cd, "document_id", lambda: MACHINE)
    return path


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "w")


@pytest.fixture
def bare(tmp_path):
    """A crew without a remote and without plans: enough to park."""
    return World(tmp_path / "w", plans=False)


# --- one move, wherever it stops: AC 3, 7, 8 ----------------------------------------------------


def green(world) -> None:
    """The Ready panel of the story's plan has judged."""
    test_board.green_lenses(world.tmp)


@pytest.mark.parametrize(
    ("act", "start", "to"),
    [
        ("park", "in_progress", "on_hold"),
        ("wake", "on_hold", "backlog"),
        ("select", "backlog", "selected"),
        ("to_backlog", "in_progress", "backlog"),
    ],
)
def test_each_act_moves_the_ticket_and_leaves_its_traces(world, monkeypatch, act, start, to):
    monkeypatch.chdir(world.root)
    world.server.put(NAMES[start])
    world.snapshot(NAMES[start])
    file = world.lay(act, start)
    assert world.run(file) == ("done", None, None)
    assert (world.server.status(), world.server.moves()) == (NAMES[to], 1)
    [comment], [row] = world.server.comments(), world.rows()
    first, *rest = comment.splitlines()
    assert "companion" in first and "wish from weside" in first
    said = "\n".join(rest)
    for part in ("Ada", "machine", NAMES[start], NAMES[to], file.stem):
        assert part in said
    assert ("What wakes it, in Ada's words: after the review" in said) is (act == "park")
    assert ("selected by coordinator@" in said) is (act == "select")
    want = {"key": KEY, "from": start, "to": to, "by": "Ada", "entry_id": file.stem}
    assert {k: row[k] for k in want} == want
    assert row.get("reopen") == ("after the review" if act == "park" else None)
    assert row.get("epic") == ("PROJ-1" if to == "backlog" else None)
    assert row.get("tier") == ("T0" if act == "select" else None)
    assert world.shown() == {("board" if to == "on_hold" else "stories"): NAMES[to]}


STEPS = [
    *((tr.Tickets, n) for n in ("read", "step", "move", "commented", "comment")),
    *((cc, n) for n in ("_mark", "_save")),
    (boardlib.StateDir, "append_transition"),
    (ts, "write_one"),
]


class Stops:
    """Dies before or after the `nth` call of any step."""

    def __init__(self, mp, nth, when):
        self.nth, self.when, self.seen = nth, when, []
        for owner, name in STEPS:
            mp.setattr(owner, name, self.around(name, getattr(owner, name)))

    def around(self, name, real):
        def call(*args, **kwargs):
            self.seen.append(name)
            here = len(self.seen) == self.nth
            if here and self.when == "before":
                raise DiedError
            got = real(*args, **kwargs)
            if here:
                raise DiedError
            return got

        return call


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("nth", range(1, 17))
def test_a_stop_at_any_step_leaves_one_move(bare, monkeypatch, nth, when):
    """Every call that reads or writes anything, in order; the last one is the result's."""
    bare.snapshot()
    file = bare.lay()
    with monkeypatch.context() as mp:
        stops = Stops(mp, nth, when)
        try:
            bare.run(file)
            stopped = False
        except DiedError:
            stopped = True
        seen = len(stops.seen)
    assert stopped is (nth <= seen)
    if not stopped:
        assert nth > 14, "the list of steps is shorter than the run"
    assert bare.run(file) == ("done", None, None)
    assert bare.run(file) == ("done", None, None)
    assert (bare.server.moves(), len(bare.server.comments()), len(bare.rows())) == (1, 1, 1)
    assert bare.shown() == {"board": "On Hold"}


def test_a_stop_before_the_mark_checks_everything_anew(bare, monkeypatch):
    file = bare.lay()
    with monkeypatch.context() as mp:
        mp.setattr(cc, "_mark", lambda *_a: (_ for _ in ()).throw(DiedError()))
        with pytest.raises(DiedError):
            bare.run(file)
    assert bare.server.moves() == 0
    bare.server.put("In Progress")
    assert bare.run(file) == ("refused", "moved_meanwhile", "in_progress")


@pytest.mark.parametrize("part", ["/transitions", "/comment"])
def test_an_answer_that_is_lost_is_a_stop(bare, part):
    """The work was done, the helper does not know it."""
    file = bare.lay()
    bare.server.change(fail=[[f"POST /rest/api/3/issue/{KEY}{part}", "lost"]])
    with pytest.raises(tr.AccessError):
        bare.run(file)
    assert bare.run(file) == ("done", None, None)
    assert (bare.server.moves(), len(bare.server.comments()), len(bare.rows())) == (1, 1, 1)


def begun(world, monkeypatch, name, **entry) -> Path:
    """A wish whose helper died right before the step `name`, after the start mark."""
    file = world.lay(**entry)
    with monkeypatch.context() as mp:
        owner = next(o for o, n in STEPS if n == name)
        mp.setattr(owner, name, lambda *_a, **_k: (_ for _ in ()).throw(DiedError()))
        with pytest.raises(DiedError):
            world.run(file)
    return file


@pytest.mark.parametrize(
    ("status", "ends", "moves"),
    [
        ("Backlog", ("done", None, None), 1),
        ("On Hold", ("done", None, None), 0),
        ("In Progress", ("refused", "moved_meanwhile", "in_progress"), 0),
        ("Done", ("refused", "moved_meanwhile", "done"), 0),
    ],
)
def test_after_the_start_mark_the_state_decides(bare, monkeypatch, status, ends, moves):
    bare.snapshot()
    file = begun(bare, monkeypatch, "move")
    bare.server.put(status)
    assert bare.run(file) == ends and bare.server.moves() == moves
    assert len(bare.rows()) == len(bare.server.comments()) == (ends[0] == "done")
    section = "stories" if status == "In Progress" else "board"
    assert bare.shown() == {section: "On Hold" if ends[0] == "done" else status}


def test_a_start_mark_nobody_can_read_leaves_it_to_the_state(bare, monkeypatch):
    file = begun(bare, monkeypatch, "move")
    cw.wish_file(file).write_text("{")
    assert bare.run(file) == ("done", None, None)
    assert (bare.server.moves(), len(bare.rows())) == (1, 1)


def test_a_moved_wish_is_done_after_the_crew_file_changed(bare, monkeypatch):
    """Red arm: a state's name that is another state's now ends it as refused."""
    file = begun(bare, monkeypatch, "commented")
    bare.crew({**CREW, "members": {}, "roles": {}, "board": {"states": {"backlog": "On Hold"}}})
    assert bare.run(file) == ("done", None, None)
    assert "From Backlog to On Hold." in bare.server.comments()[0]


def test_a_moved_wish_that_cannot_be_read_any_more_waits(bare, monkeypatch):
    file = begun(bare, monkeypatch, "commented")
    file.write_text(json.dumps({**json.loads(file.read_text()), "act": "finish"}))
    with pytest.raises(cw.LaterError):
        bare.run(file)
    assert bare.result(file) is None


def test_a_begun_wish_without_its_mark_or_its_author_waits(bare, monkeypatch):
    file = begun(bare, monkeypatch, "commented")
    cw.wish_file(file).write_text("{")
    bare.crew({**CREW, "members": {}, "roles": {}})
    with pytest.raises(cw.LaterError):
        bare.run(file)
    assert bare.result(file) is None


@pytest.mark.parametrize("status", [400, 422])
def test_a_comment_the_system_does_not_take_leaves_row_and_snapshot(bare, status):
    bare.snapshot()
    bare.server.change(fail=[[f"POST /rest/api/3/issue/{KEY}/comment", status]] * 2)
    file = bare.lay()
    for _ in range(2):
        with pytest.raises(cw.LaterError):
            bare.run(file)
        assert bare.result(file) is None
        assert len(bare.rows()) == 1 and bare.shown() == {"board": "On Hold"}
    assert bare.run(file) == ("done", None, None)
    assert (bare.server.moves(), len(bare.server.comments()), len(bare.rows())) == (1, 1, 1)


def test_a_comment_that_is_never_taken_ends_with_the_wishs_time(bare):
    """Red arm: a try a minute for good."""
    bare.server.change(fail=[[f"POST /rest/api/3/issue/{KEY}/comment", 400]] * 9)
    file = bare.lay()
    with pytest.raises(cw.LaterError):
        bare.run(file)
    bare.ahead = WEEK + 1
    assert bare.run(file) == ("done", None, None)
    assert (bare.server.moves(), bare.server.comments(), len(bare.rows())) == (1, [], 1)


def test_a_refusal_without_a_call_says_nothing_of_the_access(bare):
    """Red arm: a wish of nobody ends the gap, and the offer looks as if it worked."""
    cw._note(bare.folder, 1000.0, "unreachable")
    before = bare.state_file()
    assert bare.run(bare.lay(by="Zed")) == ("refused", "author_unknown", None)
    assert bare.server.calls() == [] and bare.state_file() == before
    bare.server.put("Done")
    assert bare.run(bare.lay())[1] == "moved_meanwhile" and bare.state_file()["gap"] is None


def test_without_a_project_key_wishes_wait_and_the_access_does_not_count(bare):
    (bare.root / ".weside" / "config.json").write_text(json.dumps({"weside": {"circle_id": 5}}))
    file = bare.lay()
    with pytest.raises(cw.LaterError):
        bare.run(file)
    with pytest.raises(tr.AccessError) as caught:
        bare.helper().probe()
    assert caught.value.gap == "refused" and bare.server.calls() == []
    assert bare.result(file) is None and not bare.state_file()["worked_at"]


def test_a_mark_nobody_can_read_writes_no_second_row(bare, monkeypatch):
    file = begun(bare, monkeypatch, "write_one")
    assert len(bare.rows()) == 1
    cw.wish_file(file).write_text("{")
    assert bare.run(file) == ("done", None, None) and len(bare.rows()) == 1


@pytest.mark.parametrize("status", ["Backlog", "In Progress", "Done"])
def test_once_moved_it_is_done_wherever_the_ticket_goes_next(bare, monkeypatch, status):
    """Red arm: the state decides here too, so the ticket moves twice or the wish ends as refused.
    The snapshot says where the ticket stands now, not where the wish took it."""
    bare.snapshot()
    file = begun(bare, monkeypatch, "commented")
    assert bare.server.status() == "On Hold"
    bare.server.put(status)
    assert bare.run(file) == ("done", None, None)
    assert (bare.server.status(), bare.server.moves()) == (status, 1)
    assert (len(bare.server.comments()), len(bare.rows())) == (1, 1)
    assert bare.shown() == {("board" if status == "Done" else "stories"): status}


def test_a_ticket_deleted_after_its_move_is_done(bare, monkeypatch):
    """Red arm: `unknown_item`, and the asker reads that nothing happened."""
    file = begun(bare, monkeypatch, "commented")
    doc = bare.server.load()
    del doc["issues"][KEY]
    bare.server.path.write_text(json.dumps(doc))
    assert bare.run(file) == ("done", None, None) and len(bare.rows()) == 1


def test_a_late_row_does_not_stand_behind_a_newer_one(bare, monkeypatch):
    """Red arm: the wish's old row passes for the last move, and the next one starts from it."""
    bare.add_row(to="backlog")
    file = begun(bare, monkeypatch, "append_transition")
    bare.add_row(to="in_progress")
    assert bare.run(file) == ("done", None, None)
    assert [r["to"] for r in bare.rows()] == ["backlog", "in_progress"]
    assert len(bare.server.comments()) == 1


def test_a_row_of_another_story_is_no_newer_one(bare, monkeypatch):
    file = begun(bare, monkeypatch, "append_transition")
    bare.add_row(to="in_progress", key="PROJ-13")
    assert bare.run(file) == ("done", None, None)
    assert [r["to"] for r in bare.rows()] == ["in_progress", "on_hold"]


def test_the_row_is_looked_up_and_written_under_the_boards_lock(bare, monkeypatch):
    """`board.py move` writes under the same one, so no newer row comes between."""
    held, real = [], boardlib.StateDir.append_transition

    def appended(state, row):
        fd = os.open(state.lock_path, os.O_RDWR)
        try:
            cc.fcntl.flock(fd, cc.fcntl.LOCK_EX | cc.fcntl.LOCK_NB)
        except BlockingIOError:
            held.append(row["to"])
        finally:
            os.close(fd)
        return real(state, row)

    monkeypatch.setattr(boardlib.StateDir, "append_transition", appended)
    assert bare.run(bare.lay()) == ("done", None, None) and held == ["on_hold"]


def test_no_wish_is_done_without_its_comment(bare):
    file = bare.lay()
    bare.server.change(fail=[["/comment", 500], [f"POST /rest/api/3/issue/{KEY}/comment", 403]])
    for _ in range(2):
        with pytest.raises(tr.AccessError):
            bare.run(file)
        assert bare.result(file) is None
    assert bare.run(file) == ("done", None, None) and bare.server.moves() == 1


def test_a_ticket_that_shows_the_move_late_is_not_moved_again_at_once(bare, monkeypatch):
    monkeypatch.setattr(cw.time, "sleep", lambda _s: None)
    file, real = bare.lay(), Server.answer

    def old(self, full, url, body):
        got = real(self, full, url, body)
        if body is None and "fields" in (got or {}):
            got["fields"]["status"]["name"] = "Backlog"
        return got

    monkeypatch.setattr(Server, "answer", old)
    with pytest.raises(cw.LaterError):
        bare.run(file)
    assert bare.server.moves() == 1 and bare.result(file) is None
    monkeypatch.setattr(Server, "answer", real)
    assert bare.run(file) == ("done", None, None) and bare.server.moves() == 1


def test_a_snapshot_fetched_meanwhile_does_not_put_the_card_back(bare):
    bare.snapshot()
    begun_at = datetime.now(timezone.utc)
    assert bare.run(bare.lay()) == ("done", None, None)
    stories = {KEY: {"status": "Backlog", "updated": "2026-01-02T09:00:00Z"}}
    ts.write(bare.board, stories, datetime.now(timezone.utc), {}, {}, begun=begun_at)
    assert bare.shown() == {"board": "On Hold"}


# --- moved meanwhile, late, taken away: AC 4, 9 --------------------------------------------------


@pytest.mark.parametrize("status", ["In Progress", "On Hold", "Done"])
def test_a_ticket_that_no_longer_stands_where_the_wish_began_is_not_moved(bare, status):
    bare.snapshot()
    bare.server.put(status)
    state = next(s for s, name in NAMES.items() if name == status)
    assert bare.run(bare.lay()) == ("refused", "moved_meanwhile", state)
    assert bare.server.moves() == 0 and bare.rows() == [] and bare.server.comments() == []
    assert set(bare.shown().values()) == {status}  # the card shows what the sentence says


@pytest.mark.parametrize("status", ["In Progress", "On Hold"])
def test_the_state_is_read_again_after_the_rules(bare, monkeypatch, status):
    """Red arm: the rules take a minute, and the ticket moves meanwhile; somebody else's move to
    the wanted state passes for the wish's own."""
    real = boardlib.refusal

    def slow(move):
        bare.server.put(status)
        return real(move)

    monkeypatch.setattr(boardlib, "refusal", slow)
    state = status.lower().replace(" ", "_")
    assert bare.run(bare.lay()) == ("refused", "moved_meanwhile", state)
    assert bare.server.moves() == 0


@pytest.mark.parametrize("began", [False, True])
def test_after_seven_days_it_is_expired_and_never_applied(bare, monkeypatch, began):
    file = begun(bare, monkeypatch, "move") if began else bare.lay()
    bare.ahead = WEEK + 1
    assert bare.run(file) == ("expired", None, None) and bare.server.moves() == 0


def test_a_move_that_came_through_counts_after_its_time_too(bare, monkeypatch):
    file = begun(bare, monkeypatch, "commented")
    bare.ahead = WEEK + 1
    assert bare.run(file) == ("done", None, None) and len(bare.server.comments()) == 1


@pytest.mark.parametrize("began", [False, True])
@pytest.mark.parametrize("how", ["entry gone", "other machine", "said by weside"])
def test_after_a_move_of_the_board_nothing_is_applied(bare, monkeypatch, began, how):
    file = begun(bare, monkeypatch, "move") if began else bare.lay()
    if how == "entry gone":
        file.unlink()
    elif how == "other machine":
        file.write_text(json.dumps({**json.loads(file.read_text()), "document_id": "other"}))
    else:
        reason = {"reason": {"code": "other_machine"}}
        (bare.folder / f"{CIRCLE}.weside.json").write_text(json.dumps(reason))
    assert bare.run(file) is None and bare.server.moves() == 0


def test_a_move_of_the_board_right_after_the_start_mark_stops_the_move(bare, monkeypatch):
    file, real = bare.lay(), cc._mark

    def marked(*args):
        real(*args)
        file.write_text(json.dumps({**json.loads(file.read_text()), "document_id": "other"}))

    monkeypatch.setattr(cc, "_mark", marked)
    assert bare.run(file) is None and bare.server.moves() == 0


# --- the rules: AC 5, 6 ---------------------------------------------------------------------------


def edit(world, name, old, new, merge=True) -> None:
    path = world.docs / name
    assert old in path.read_text()
    path.write_text(path.read_text().replace(old, new, 1))
    if merge:
        world.merge()


def several(world, runs="coordinator") -> None:
    """A crew of two people: the machine's is Hal, In progress is Ida's."""
    humans = {
        "hal": {
            "name": "Hal",
            "email": "t@example.com",
            "runs": [runs],
            "decides": ["money"],
        },
        "ida": {"name": "Ida", "email": "ida@example.com", "owns_states": ["in_progress"]},
    }
    crew = {k: v for k, v in CREW.items() if k != "human"}
    world.crew({**crew, "humans": humans})
    git(world.root, "config", "user.email", "t@example.com")


def refused_cases() -> list:
    epic, story = "PROJ-1-epic.md", f"{KEY}-story.md"
    return [
        ("role_may_not", {"by": "Cy"}, None),
        ("role_may_not", {"by": "Bo", "act": "select"}, None),
        ("role_may_not", {"by": "Bo"}, lambda w: w.server.issue(components=["Other"])),
        ("role_may_not", {"by": "Bo"}, lambda w: w.server.issue(components=[])),
        ("author_unknown", {"by": "Zed"}, None),
        ("author_unknown", {"by": None}, None),
        ("author_unknown", {"author": {"role": "creator"}}, None),
        ("unknown_item", {"target": {"kind": "work_item", "key": "PROJ-99"}}, None),
        ("unknown_item", {"target": {"kind": "work_item", "key": "OTHER-1"}}, None),
        ("unknown_item", {"target": {"kind": "work_item", "key": "no key"}}, None),
        ("trigger_missing", {"text": None}, None),
        ("trigger_missing", {"text": " \x07\u200b "}, None),
        ("epic_missing", {"act": "to_backlog"}, lambda w: w.server.issue(parent=None)),
        ("epic_not_approved", {"act": "to_backlog"}, lambda w: w.server.issue(parent="PROJ-8")),
        (
            "epic_not_approved",
            {"act": "to_backlog"},
            lambda w: edit(w, epic, "status: approved", "status: draft"),
        ),
        (
            "not_on_the_line",
            {"act": "to_backlog"},
            lambda w: edit(w, epic, "line: [PROJ-12, ", "line: ["),
        ),
        (
            "plan_missing",
            {"act": "select"},
            lambda w: ((w.docs / story).unlink(), w.merge()),
        ),
        (
            "plan_not_ready",
            {"act": "select"},
            lambda w: edit(w, story, "**Then** it writes", "it writes"),
        ),
        ("risk_unknown", {"act": "select"}, lambda w: (w.risk("exit 2"), w.merge())),
        ("review_missing", {"act": "select"}, lambda w: (w.risk("echo T2"), w.merge())),
        ("other_owner", {}, several),
        ("not_possible_there", {}, lambda w: w.server.change(off=["On Hold"])),
        ("not_possible_there", {}, lambda w: w.server.change(fail=[["POST", 400]])),
        ("unreadable", {"from_state": "done"}, None),
        ("unreadable", {"act": "finish"}, None),
        ("unreadable", {"text": "x" * 201}, None),
        ("unreadable", {"text": "\ud800"}, None),
        ("unreadable", {"act": "wake", "from_state": "on_hold", "text": "x"}, None),
        ("unreadable", {"later_field": 1}, None),
        ("unreadable", {"target": {"kind": "question", "key": KEY}}, None),
    ]


@pytest.mark.parametrize("case", range(len(refused_cases())))
def test_each_rule_refuses_by_its_name(world, monkeypatch, case):
    name, entry, prepare = refused_cases()[case]
    monkeypatch.chdir(world.root)
    if prepare:
        prepare(world)
    act = entry.get("act")
    start = {"to_backlog": "in_progress", "wake": "on_hold"}.get(act, "backlog")
    if name == "other_owner":
        start = "in_progress"
    if KEY in world.server.load()["issues"]:
        world.server.put(NAMES[start])
    file = world.lay(**{"start": start, **entry})
    if "act" in entry and act != "finish":
        doc = {**json.loads(file.read_text()), "text": entry.get("text")}
        file.write_text(json.dumps(doc))
    assert world.run(file) == ("refused", name, None)
    assert (world.server.moves(), world.rows(), world.server.comments()) == (0, [], [])


def test_the_cases_name_every_rule():
    listed = {name for name, _, _ in refused_cases()} | {"moved_meanwhile"}
    assert listed == {*cw.boardlib.REFUSALS.values(), *LISTED}


LISTED = {
    *("moved_meanwhile", "role_may_not", "author_unknown", "unknown_item", "trigger_missing"),
    *("epic_missing", "epic_not_approved", "not_on_the_line", "plan_missing", "plan_not_ready"),
    *("risk_unknown", "review_missing", "other_owner", "not_possible_there", "unreadable"),
}


@pytest.mark.parametrize(
    ("states", "act", "start", "row", "to"),
    [
        ({"selected": "Backlog"}, "wake", "on_hold", "on_hold", "backlog"),
        ({"selected": "Backlog"}, "park", "selected", "selected", "on_hold"),
        ({"selected": "Backlog"}, "park", "backlog", None, "on_hold"),
        ({"selected": "In Progress"}, "to_backlog", "selected", "selected", "backlog"),
    ],
)
def test_of_states_that_share_a_status_the_boards_last_row_decides(
    world, states, act, start, row, to
):
    """Red arm: the ticket's status alone names the first of them, and the wish is refused."""
    world.crew({**CREW, "board": {"states": states}})
    world.server.put({**NAMES, **states}[start])
    if row:
        world.add_row(to=row)
    assert world.run(world.lay(act, start)) == ("done", None, None)
    assert world.server.moves() == 1 and world.rows()[-1]["to"] == to


def test_a_board_move_within_one_status_is_a_move_meanwhile(bare, monkeypatch):
    bare.crew({**CREW, "board": {"states": {"selected": "Backlog"}}})
    bare.add_row(to="backlog")
    file = begun(bare, monkeypatch, "move")
    bare.add_row(to="selected")
    assert bare.run(file) == ("refused", "moved_meanwhile", "selected")
    assert bare.server.moves() == 0


@pytest.mark.parametrize("act", ["park", "to_backlog"])
def test_a_session_that_moved_to_another_state_of_the_wanted_status_went_first(
    world, monkeypatch, act
):
    """Red arm: the ticket has the wanted status, and the wish is `done` with nothing moved."""
    world.crew({**CREW, "board": {"states": {"on_hold": "Backlog"}}})
    world.server.put("In Progress")
    world.add_row(to="in_progress")
    file = begun(world, monkeypatch, "move", act=act, start="in_progress")
    world.server.put("Backlog")
    there = "backlog" if act == "park" else "on_hold"
    world.add_row(to=there)
    assert world.run(file) == ("refused", "moved_meanwhile", there)
    assert world.server.moves() == 0 and len(world.rows()) == 2


@pytest.mark.parametrize("mark", ["whole", "not moved", "unreadable"])
def test_the_wishs_own_row_is_no_newer_one(bare, monkeypatch, mark):
    bare.crew({**CREW, "board": {"states": {"on_hold": "Backlog"}}})
    bare.server.put("In Progress")
    bare.add_row(to="in_progress")
    file = begun(bare, monkeypatch, "write_one", start="in_progress")
    assert bare.rows()[-1]["entry_id"] == file.stem
    path = cw.wish_file(file)
    if mark == "not moved":
        path.write_text(json.dumps({**json.loads(path.read_text()), "moved_at": None}))
    if mark == "unreadable":
        path.write_text("{")
    assert bare.run(file) == ("done", None, None)
    assert bare.server.moves() == 1 and len(bare.rows()) == 2


def test_the_rules_come_from_the_repos_default_branch(world):
    """Red arm: a crew without `rules_from` in a repo whose default branch is no `main`."""
    git(world.tmp / "r", "symbolic-ref", "HEAD", "refs/heads/trunk")
    git(world.root, "push", "-q", "origin", "HEAD:refs/heads/trunk", ":refs/heads/main")
    git(world.root, "fetch", "-q", "--prune", "origin")
    git(world.root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    world.server.put("On Hold")
    assert world.run(world.lay("wake", "on_hold")) == ("done", None, None)


def test_a_component_owner_parks_and_wakes_its_own(world):
    assert world.run(world.lay(by="bO ")) == ("done", None, None)  # as weside compares names
    assert world.run(world.lay("wake", "on_hold", by="Bo")) == ("done", None, None)


@pytest.mark.parametrize(
    ("slug", "may"),
    [
        ("pat", dict.fromkeys(cw.ACTS, "all")),
        ("ada", dict.fromkeys(cw.ACTS, "all")),
        ("bo", {"park": ["Shop"], "wake": ["Shop"]}),
        ("cy", {}),
    ],
)
def test_who_may_wish_what(slug, may):
    assert cw.may_wish(CREW, slug, HERE) == may


@pytest.mark.parametrize("runs", ["product", "coordinator"])
def test_with_several_humans_select_is_offered_only_where_its_rule_lets_it(
    world, monkeypatch, runs
):
    """Red arm: an offer the machine then refuses every time."""
    monkeypatch.chdir(world.root)
    several(world, runs)
    crew = json.loads((world.root / ".weside" / "crew.json").read_text())
    offered = {s for s in CREW["members"] if "select" in cw.may_wish(crew, s, world.root)}
    assert offered == ({"pat"} if runs == "product" else set())
    assert set(cw.may_wish(crew, "ada", world.root)) == {"park", "wake", "to_backlog"}
    assert world.run(world.lay("select"))[1] == "role_may_not"
    if runs == "product":
        assert world.run(world.lay("select", by="Pat")) == ("done", None, None)
        assert "selected by product@hal" in world.server.comments()[0]


def test_two_members_of_one_name_are_nobody(bare):
    members = {**CREW["members"], "ada2": {"name": "ADA"}}
    bare.crew({**CREW, "members": members})
    assert bare.run(bare.lay()) == ("refused", "author_unknown", None)


def test_the_rules_read_what_is_merged_not_the_checkout(world, monkeypatch):
    """Red arm: a main checkout behind main, whose epic, plan and receipt landed just now."""
    monkeypatch.chdir(world.root)
    old = git(world.root, "rev-parse", "HEAD").strip()
    edit(world, "PROJ-1-epic.md", "status: approved", "status: approved ")
    (world.root / "seen").write_text("only on main")
    world.risk('test -z "$TICKET_TOKEN" && echo T0')
    world.merge()
    git(world.root, "reset", "-q", "--hard", old)
    git(world.root, "update-ref", "refs/remotes/origin/main", old)
    for path in world.docs.iterdir():
        path.unlink()
    trees, real = [], cw.boardlib.ready_gate.story_failures

    def gate(plan, text=None):
        trees.append((plan.parents[2] / "seen").exists())
        return real(plan, text)

    monkeypatch.setattr(cw.boardlib.ready_gate, "story_failures", gate)
    assert world.run(world.lay("select")) == ("done", None, None) and trees == [True]
    world.server.put("In Progress")
    assert world.run(world.lay("to_backlog", "in_progress")) == ("done", None, None)
    assert git(world.root, "worktree", "list").count("\n") == 1  # no tree is left


@pytest.mark.parametrize("act", ["select", "to_backlog"])
def test_a_remote_that_does_not_answer_makes_the_wish_wait(world, act):
    git(world.root, "remote", "set-url", "origin", str(world.tmp / "nowhere"))
    start = "backlog" if act == "select" else "in_progress"
    world.server.put(NAMES[start])
    file = world.lay(act, start)
    with pytest.raises(cw.LaterError):
        world.run(file)
    assert world.result(file) is None and world.server.moves() == 0


def test_a_risk_plan_needs_its_panel_and_the_comment_names_it(world, monkeypatch):
    monkeypatch.chdir(world.root)
    world.risk("echo T2")
    world.merge()
    green(world)
    assert world.run(world.lay("select", by="Pat")) == ("done", None, None)
    assert world.rows()[-1]["tier"] == "T2"
    assert f"panel ready-{KEY}" in world.server.comments()[0]
    assert "selected by product@" in world.server.comments()[0]


def test_a_state_under_the_name_of_another_is_not_moved_to(world):
    """Red arm: the crew file gives the backlog the name of On hold, and a wake moves nowhere."""
    world.add_row(to="on_hold")
    world.crew({**CREW, "board": {"states": {"backlog": "On Hold"}}})
    world.server.put("On Hold")
    assert world.run(world.lay("wake", "on_hold")) == ("refused", "not_possible_there", None)
    assert world.server.calls("POST") == []


# --- the access: AC 9, 16 -------------------------------------------------------------------------


def test_the_machine_carries_a_wish_out_and_says_that_it_can(bare):
    bare.access()
    bare.collector()
    bare.turn()
    assert bare.state_file()["worked_at"] and bare.state_file()["gap"] is None
    assert cw.offered(bare.folder, bare.root)
    assert bare.ends(bare.lay()) == ("done", None, None)
    assert bare.server.moves() == 1


def test_the_same_entry_twice_has_the_same_result(bare):
    bare.access()
    bare.collector()
    file = bare.lay()
    assert bare.ends(file) == ("done", None, None)
    file.with_name(f"{file.stem}.result.json").unlink()
    bare.collector()
    assert bare.ends(file) == ("done", None, None)
    assert (bare.server.moves(), len(bare.server.comments()), len(bare.rows())) == (1, 1, 1)


def test_a_locked_access_makes_wishes_wait_and_says_so_without_one_too(bare):
    bare.access()
    bare.collector()
    bare.turn()
    worked = bare.state_file()["worked_at"]
    (bare.tmp / "locked").touch()
    bare.ahead += cw.PROBE_S + 1
    bare.turn()
    state = bare.state_file()
    assert (state["gap"], state["worked_at"]) == ("locked", worked) and state["since"]
    assert cw.offered(bare.folder, bare.root)["gap"] == "locked"  # the offer stays
    file = bare.lay()
    for _ in range(4):
        bare.ahead += cw.PAUSE_S[1]
        bare.turn()
    assert bare.server.moves() == 0 and not file.with_name(f"{file.stem}.result.json").exists()
    assert bare.state_file()["since"] == state["since"]
    (bare.tmp / "locked").unlink()
    bare.ahead += cw.PAUSE_S[1]
    assert bare.ends(file) == ("done", None, None) and bare.state_file()["gap"] is None


@pytest.mark.parametrize(
    ("status", "gap"), [(401, "refused"), (503, "unreachable"), ("network", "unreachable")]
)
def test_an_access_that_fails_is_tried_again_ever_later(bare, status, gap):
    bare.access()
    bare.collector()
    bare.turn()
    file = bare.lay()
    bare.server.change(fail=[["/issue/", status]] * 3)
    pauses = []
    for _ in range(3):
        before = len(bare.started("apply"))

        def tried(before=before):
            return len(bare.started("apply")) > before and not bare.wishes.busy()

        bare.turn(tried)
        bare.turn()
        assert bare.state_file()["gap"] == gap
        pauses.append(bare.wishes.pause)
        bare.ahead += bare.wishes.pause + cw.AGAIN_S
    assert pauses == [5, 10, 20]
    assert bare.ends(file) == ("done", None, None) and bare.state_file()["gap"] is None


def test_an_access_without_a_right_is_refused(bare):
    bare.access()
    bare.server.change(rights=["BROWSE_PROJECTS", "ADD_COMMENTS"])
    bare.collector()
    bare.turn()
    assert bare.state_file()["gap"] == "refused" and not bare.state_file()["worked_at"]
    assert cw.offered(bare.folder, bare.root) is None  # it never worked


def test_a_wish_that_fails_here_holds_up_no_other(bare):
    """Red arm: one bad entry is tried for good, and the next one never."""
    bare.access()
    bare.collector()
    bad, good = bare.lay(), bare.lay(target={"kind": "work_item", "key": "PROJ-13"})
    bare.server.issue("PROJ-13")
    cw.wish_file(bad).parent.mkdir()
    cw.wish_file(bad).write_text(json.dumps({"moved_at": None}))  # a mark that lacks its rest
    bare.server.put("On Hold")
    assert bare.ends(good) == ("done", None, None)
    assert bare.result(bad) is None and any("KeyError" in line for line in bare.log)


@pytest.mark.parametrize("pause", [0, 40, 300])  # of 80 seconds and of the longest one next
def test_one_ticket_that_gets_no_answer_holds_up_no_other(bare, pause):
    """Red arm: the oldest wish is tried again first after each pause, and the next one never."""
    bare.access()
    bare.collector()
    bare.turn()
    bare.wishes.pause = pause
    bare.server.issue("PROJ-13")
    bare.server.change(fail=[[f"/issue/{KEY}", 503]] * 99)
    bad, good = bare.lay(), bare.lay(target={"kind": "work_item", "key": "PROJ-13"})
    done = good.with_name(f"{good.stem}.result.json")
    for _ in range(4):
        bare.turn()
        bare.ahead += bare.wishes.pause
    assert json.loads(done.read_text())["result"] == "done"
    assert bare.result(bad) is None and bare.server.moves() == 1


def test_why_a_wish_waits_stands_in_the_log_once(bare):
    """Red arm: a remote that never answers, and seven days without a word."""
    bare.access()
    bare.collector()
    bare.server.put("In Progress")
    file = bare.lay("to_backlog", "in_progress")
    for _ in range(3):
        bare.turn()
        bare.ahead += cw.AGAIN_S
    assert len(bare.started("apply")) > 1
    assert [line for line in bare.log if file.stem in line] == [
        f"wish {file.stem}: waits, origin/main cannot be fetched"
    ]


def test_a_moved_wish_is_never_refused_when_the_crews_circle_changes(bare, monkeypatch):
    bare.access()
    file = begun(bare, monkeypatch, "commented")
    bare.collector()
    bare.applier.home = lambda: CIRCLE + 1
    assert bare.ends(file) == ("done", None, None)


def test_an_entry_that_lapsed_expires_while_the_access_is_locked(bare):
    bare.access()
    (bare.tmp / "locked").touch()
    bare.collector()
    file = bare.lay()
    bare.turn()
    bare.ahead = WEEK + 1
    assert bare.ends(file) == ("expired", None, None) and bare.server.moves() == 0


def test_without_the_access_file_nothing_starts_and_nothing_is_offered(bare):
    bare.collector()
    file = bare.lay()
    bare.turn()
    assert bare.wishes.helper is None and bare.result(file) is None
    assert cw.offered(bare.folder, bare.root) is None and not (bare.folder / cw.STATE).exists()


@pytest.mark.parametrize(
    "how",
    [
        "others may write it",
        "others may write its folder",
        "a link",
        "http",
        "another host",
        "a user in the address",
        "a port",
        "another folder",
        "twice",
        "a field more",
        "no command",
        "a variable of the helper's own",
        "no JSON",
    ],
)
def test_an_access_file_that_does_not_count_starts_nothing(bare, how):
    change = {
        "http": {"address": "http://acme.atlassian.net"},
        "another host": {"address": "https://acme.example"},
        "a user in the address": {"address": "https://me@acme.atlassian.net"},
        "a port": {"address": "https://acme.atlassian.net:444"},
        "another folder": {"folder": str(bare.tmp)},
        "a field more": {"more": 1},
        "no command": {"command": [""]},
        "a variable of the helper's own": {"variable": "PATH"},
    }.get(how, {})
    path = bare.access(**change)
    if how == "others may write it":
        path.chmod(0o620)
    if how == "others may write its folder":
        path.parent.chmod(0o777)
    if how == "a link":
        path.rename(path.with_name("elsewhere"))
        path.symlink_to(path.with_name("elsewhere"))
    if how == "twice":
        path.write_text(json.dumps(json.loads(path.read_text()) * 2))
    if how == "no JSON":
        path.write_text("{")
    cc._save(bare.folder / cw.STATE, {"worked_at": stamp(time.time())})
    bare.collector()
    file = bare.lay()
    bare.turn()
    assert bare.started() == [] and bare.result(file) is None
    assert cw.offered(bare.folder, bare.root) is None
    assert not any(ADDRESS in line or ACCOUNT in line for line in bare.log)


def test_the_token_stands_nowhere_but_in_the_helper(world, monkeypatch):
    """In no argument, file or log line, and in no program the helper starts; the collector never
    has it. The ticketing system repeats it in an error."""
    dump = world.tmp / "risk-env"
    world.risk(f"env > {dump}; echo T0")
    world.merge()
    world.access()
    world.collector()
    world.turn()
    world.server.change(fail=[["/issue/", 401]])
    file = world.lay("select")
    world.turn()
    world.turn()
    world.ahead += cw.PAUSE_S[1]
    assert world.ends(file) == ("done", None, None)
    names = {line.split("=", 1)[0] for line in dump.read_text().splitlines()}
    assert "HOME" in names and not names & {"TICKET_TOKEN", "VAULT_SESSION"}
    assert TOKEN not in dump.read_text() + json.dumps(world.started()) + "\n".join(world.log)
    assert TOKEN not in json.dumps(dict(os.environ))
    for path in [p for p in world.tmp.rglob("*") if p.is_file() and p.name != "vault.py"]:
        assert TOKEN.encode() not in path.read_bytes(), path


# --- one helper at a time, and it ends with the service: AC 7 ---------------------------------------


@pytest.fixture
def held(bare):
    """A helper that has its start mark and stands at the ticketing system."""
    bare.access()
    bare.collector()
    bare.turn()
    file = bare.lay()
    (bare.tmp / "slow").touch()

    def reached():
        return (bare.tmp / "reached").exists()

    bare.turn(reached)
    yield bare, file
    (bare.tmp / "slow").unlink(missing_ok=True)
    if bare.wishes.helper:
        bare.wishes.helper.proc.kill()


def test_a_new_collector_starts_no_second_helper(held):
    world, file = held
    first, before = world.wishes.helper, len(world.started())
    world.collector()
    for _ in range(20):
        world.applier.turn(world.board)
        time.sleep(0.01)
    assert len(world.started()) == before and world.wishes.busy()
    (world.tmp / "slow").unlink()
    first.proc.wait(20)
    assert world.ends(file) == ("done", None, None) and world.server.moves() == 1


def test_the_helper_is_in_the_collectors_process_group(held):
    """`weside crew service stop` ends that whole group."""
    world, _file = held
    assert os.getpgid(world.wishes.helper.proc.pid) == os.getpgid(0)


def test_a_helper_that_is_stopped_moves_nothing_until_the_next_start(held):
    world, file = held
    helper = world.wishes.helper.proc
    helper.send_signal(signal.SIGTERM)
    helper.wait(20)
    (world.tmp / "slow").unlink()
    assert world.server.moves() == 0 and world.result(file) is None
    world.collector()
    assert world.ends(file) == ("done", None, None) and world.server.moves() == 1


def test_a_helper_that_hangs_is_ended(held):
    world, file = held
    helper = world.wishes.helper.proc
    world.ahead += cw.HELPER_S + 61
    world.applier.turn(world.board)
    assert helper.wait(20) != 0
    (world.tmp / "slow").unlink()
    world.turn()
    world.ahead += cw.PAUSE_S[1]
    assert world.ends(file) == ("done", None, None) and world.server.moves() == 1


def test_a_command_that_closes_what_it_inherits_still_runs_one_helper(bare):
    """`_launch` hands the lock down; a command may not."""
    run = "import os, sys; os.closerange(3, 256); os.execv(sys.argv[1], sys.argv[1:])"
    bare.access([sys.executable, "-c", run, sys.executable, str(bare.vault()), "--"])
    bare.collector()
    assert bare.ends(bare.lay()) == ("done", None, None)
    assert bare.state_file()["gap"] is None


def test_nothing_is_sent_to_a_session(world, monkeypatch):
    """AC 2: whoever works on the story hears nothing from the machine."""
    monkeypatch.setattr(cc, "_lay_order", lambda *_a: pytest.fail("an order for a session"))
    world.server.put("In Progress")
    before = {p for p in world.state.rglob("*") if p.is_file()}
    assert world.run(world.lay("park", "in_progress")) == ("done", None, None)
    new = {p.name for p in world.state.rglob("*") if p.is_file()} - {p.name for p in before}
    assert {n for n in new if not n.endswith((".lock", ".json"))} == {"board-transitions.jsonl"}
    assert json.loads(world.board.read_text()) == {}


def test_a_helper_that_reaches_its_time_limit_says_so(bare):
    bare.access()
    with pytest.raises(SystemExit) as caught:
        cw._ends(bare.folder)(signal.SIGALRM, None)
    assert caught.value.code == cw.LATER
    assert bare.state_file()["fault"] == f"not done within {cw.HELPER_S} seconds"
    cc._save(bare.folder / cw.STATE, {})
    with pytest.raises(SystemExit):
        cw._ends(bare.folder)(signal.SIGTERM, None)
    assert bare.state_file()["fault"] is None


def test_old_wishes_go(bare):
    bare.access()
    file = bare.lay()
    bare.run(file)
    bare.collector()
    bare.ahead = cc.KEEP_S + 60
    bare.turn()
    assert not cw.wish_file(file).exists()
