"""crew_commands.py: a command from weside runs at most once, never late, and only in its own circle.
The poller and the tails are the real ones, on files of the test's own; no session gets a line."""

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
import event_poller as ep  # noqa: E402
import event_sources as es  # noqa: E402
import event_tail as et  # noqa: E402

MACHINE = "machine-0001"
CREW = {
    "version": 2,
    "roles": {"coordinator": "ada", "hr": "eve", "machinery": "kim"},
    "members": {
        "ada": {"name": "Ada", "workplace": "."},
        "eve": {"name": "Eve", "workplace": "."},
        "kim": {"name": "Kim", "workplace": "."},
    },
}
CIRCLE, FOREIGN = 5, 6


class DiedError(BaseException):
    """The collector is gone: no `except Exception` on the way sees it."""


class World:
    def __init__(self, tmp: Path, monkeypatch):
        self.tmp, self.mp = tmp, monkeypatch
        self.now = float(int(time.time()))  # the files' own times are the real clock's
        self.root, self.state = tmp / "repo", tmp / "state"
        (self.root / ".weside").mkdir(parents=True)
        self.crew_file = self.root / ".weside" / "crew.json"
        self.crew_file.write_text(json.dumps(CREW))
        self.config({"weside": {"circle_id": CIRCLE}, "events": {"routes": {}}})
        self.entries = self.state / "crew" / f"{CIRCLE}.entries"
        self.entries.mkdir(parents=True)
        self.events = ep.events_dir(self.root)
        self.folder = self.state / "crew"
        self.log: list = []
        self.heard: list = []  # (session, the line)
        self.tails: dict = {}
        self.items: dict = {CIRCLE: [], FOREIGN: []}
        self.offers = [*cc.TABLE]
        self.board = tmp / "state" / "board.json"
        self.start()

    def config(self, doc) -> None:
        (self.root / ".weside" / "config.json").write_text(json.dumps(doc))

    def start(self) -> None:
        """A collector and a poller as fresh processes have them: nothing in memory."""
        commands = cc.Commands(self.folder, self.root, self.log.append, clock=self.clock)
        self.applier = ca.Applier(
            self.folder, self.log.append, clock=self.clock, commands=commands
        )
        self.poller = ep.Poller(self.root, self.events, clock=self.clock, env={})

    def clock(self) -> float:
        return self.now

    def session(self, who, role="companion", circle=CIRCLE, tail=True, member=None, **facts):
        sid = f"sid-{who}-0000"
        row = {"name": who, "role": role, "member": member, "state": "idle", "activity": "idle"}
        row.update(is_companion=role == "companion", started_by=None, said_at=None)
        row.update(facts)
        self.items[circle].append({"kind": "session", "key": sid, "facts": row, "text": {}})
        if tail:
            sock = self.tmp / f"{who}.sock"
            sock.touch()
            self.tails[who] = et.Tail(
                self.root,
                self.events,
                str(sock),
                "token",
                member,
                [],
                session_id=sid,
                clock=self.clock,
                send=lambda _sock, _token, text, sid=sid: self.heard.append((sid, text)),
            )
        return sid

    def documents(self) -> None:
        for circle, items in self.items.items():
            offers = [{"name": n} for n in self.offers]
            doc = {"document_id": MACHINE, "items": items, "commands": offers}
            (self.folder / f"{circle}.json").write_text(json.dumps(doc))

    def lay(self, command, option=None, left=600, age=0.0, clock_off=0, **more) -> Path:
        """An entry as the carrier writes it, `age` seconds ago; `clock_off`: how far weside's clock
        is from the machine's."""
        eid = str(uuid.uuid4())
        tap = self.now - age - (600 - left) + clock_off
        doc = {
            "document_id": MACHINE,
            "moved_at": None,
            "entry_id": eid,
            "kind": "command",
            "target": None,
            "text": None,
            "author": {"role": "creator"},
            "created_at": stamp(tap),
            "expires_at": stamp(tap + 600),
            "command": command,
            "option": option,
            "client_command_id": str(uuid.uuid4()),
            "expires_in_s": left,
            **more,
        }
        file = self.entries / f"{eid}.json"
        file.write_text(json.dumps({k: v for k, v in doc.items() if v != "absent"}))
        os.utime(file, (self.now - age, self.now - age))
        return file

    def beat(self) -> None:
        for tail in self.tails.values():
            tail.cycle()

    def turn(self, seconds=0.0, polls=True) -> None:
        """Time passes, then each process has one look."""
        self.now += seconds
        self.documents()
        self.beat()
        self.applier.turn(self.board)
        if polls:
            self.poller.orders()
            self.beat()
            self.applier.turn(self.board)

    def lines(self) -> list:
        return [sid for sid, _ in self.heard]

    def run(self, file) -> dict:
        return json.loads((self.folder / f"{CIRCLE}.runs" / file.name).read_text())

    def reach(self, file) -> dict:
        found = cc.reach(self.folder, CIRCLE, self.now)[file.stem]["sessions"]
        return {s["name"]: s for s in found}

    def orders(self) -> list:
        folder = self.events / "orders"
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def stamp(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")


def result(file: Path):
    path = file.with_name(f"{file.stem}.result.json")
    if not path.exists():
        return None
    got = json.loads(path.read_text())
    return got["result"], got["detail"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("WE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(ca.cd, "document_id", lambda: MACHINE)
    return World(tmp_path, monkeypatch)


# --- AC 6: this circle only ----------------------------------------------------------------------


def test_a_command_reaches_no_session_of_another_circle(world):
    a, b = world.session("ada", member="ada"), world.session("m-1", role="master")
    world.session("other", circle=FOREIGN)
    world.session("w-1", role="worker", started_by=b)
    file = world.lay("resume")
    world.turn()
    assert sorted(world.lines()) == sorted([a, b])
    assert all(file.stem in text and "never an approval" in text for _, text in world.heard)
    reach = world.reach(file)
    assert set(reach) == {"ada", "m-1"}
    assert (reach["m-1"]["workers"], reach["ada"]["workers"]) == (1, 0)
    assert "other" not in (world.folder / f"{CIRCLE}.runs" / file.name).read_text()
    assert result(file) == ("done", None)


# --- AC 10: at most one start, over a stop at every step -------------------------------------------

STEPS = [(cc, "_mark"), (cc, "_lay_order"), (cc, "_save"), (ca.Applier, "lay")]


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("step", STEPS, ids=lambda s: s[1])
@pytest.mark.parametrize(
    ("command", "nth"), [("resume", 1), ("retro", 1), ("retro", 2), ("retro", 3)]
)
def test_a_command_starts_once_whatever_step_it_dies_at(world, command, step, when, nth):
    hr = world.session("eve", member="eve")
    a = world.session("ada", member="ada")
    file = world.lay(command, "drop" if command == "retro" else None)
    (owner, name), seen = step, []
    real = getattr(owner, name)

    def dies(*args, **kwargs):
        seen.append(1)
        if len(seen) == nth:
            if when == "after":
                real(*args, **kwargs)
            raise DiedError
        return real(*args, **kwargs)

    world.mp.setattr(owner, name, dies)
    for n in range(12):
        try:
            world.turn(20)
            if command == "retro" and n == 5:
                for sid in (hr, a):
                    cc.reply(world.folder, file.stem, sid, "2", world.now)
        except DiedError:
            world.start()
        except cc.ReplyError:
            assert command == "retro"  # it never started
    world.turn(3000)
    world.turn(1)
    ordered = [text for _, text in world.heard if text.startswith(f"command {command} ")]
    ended = [text for _, text in world.heard if text.startswith("command retro_end ")]
    assert len(ordered) <= 2 and len({sid for sid, t in world.heard if t in ordered}) == len(
        ordered
    )
    assert len(ended) <= 1
    if not (seen and len(seen) >= nth):
        assert len(ordered) == 2  # the step came less often: nothing died
    if len(ordered) == 2:
        assert result(file) == ("done", None)
    else:  # what nobody can know afterwards
        assert result(file) == ("unknown", None)
    # the entry arrives again, its result long gone
    world.mp.setattr(owner, name, real)
    file.with_name(f"{file.stem}.result.json").unlink()
    count = len(world.heard)
    os.utime(file, (world.now, world.now))
    world.start()
    world.turn(1)
    assert len(world.heard) == count and result(file)[0] in ("done", "unknown")


def test_a_stop_before_the_mark_starts_it_and_one_after_it_does_not(world):
    """The two sides of the mark: before it nothing happened, after it nobody knows."""
    world.session("ada", member="ada")
    real = cc._mark
    for when, want in (("before", "done"), ("after", "unknown")):

        def dies(*args, when=when):
            if when == "after":
                real(*args)
            raise DiedError

        file = world.lay("resume")
        world.mp.setattr(cc, "_mark", dies)
        with pytest.raises(DiedError):
            world.turn()
        world.mp.setattr(cc, "_mark", real)
        world.start()
        world.turn(5)
        assert result(file) == (want, None)
    assert len(world.heard) == 1


def test_an_unreadable_run_counts_as_started(world):
    world.session("ada", member="ada")
    file = world.lay("resume")
    runs = world.folder / f"{CIRCLE}.runs"
    runs.mkdir()
    (runs / file.name).write_text("{half")
    world.turn()
    assert world.heard == [] and result(file) == ("unknown", None)


def test_an_order_that_cannot_be_written_ends_as_unknown(world):
    world.session("ada", member="ada")
    file = world.lay("resume")

    def full(*_args):
        raise OSError(28, "disk full")

    world.mp.setattr(cc, "_lay_order", full)
    world.turn()
    assert world.heard == [] and result(file) == ("unknown", None)


@pytest.mark.parametrize("how", ["stopped", "head", "machine"])
def test_a_board_that_moved_sends_out_nothing_more(world, how):
    sids = [world.session(f"m-{n}", role="master") for n in range(6)]
    file = world.lay("resume")
    world.turn()
    assert len(world.heard) == 3  # the other three wait their half minute
    if how == "stopped":
        (world.entries / "stopped").mkdir()
        file.rename(world.entries / "stopped" / file.name)
    elif how == "head":
        head = {"schema_version": 1, "reason": {"code": "other_machine"}}
        (world.folder / f"{CIRCLE}.weside.json").write_text(json.dumps(head))
    else:
        world.mp.setattr(ca.cd, "document_id", lambda: "machine-0002")
    world.turn(1, polls=False)
    assert world.orders() == []
    fresh = world.lay("state", document_id="machine-0002" if how == "machine" else MACHINE)
    for _ in range(4):
        world.turn(30)
    assert len(world.heard) == 3 + (6 if how == "stopped" else 0) + (6 if how == "machine" else 0)
    assert how != "head" or result(fresh) is None
    assert len(sids) == 6


# --- AC 9, 12: never late -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        {"left": 0},
        {"left": 30, "age": 31},
        {"expires_in_s": "absent"},
        {"expires_in_s": -1},
        {"expires_in_s": 601},
        {"expires_in_s": True},
        {"expires_in_s": "60"},
        {"age": -5},  # a file from the future: the clock was set back
        {"expires_at": None},
    ],
)
def test_a_late_command_runs_nowhere(world, bad):
    world.session("ada", member="ada")
    file = world.lay("resume", **bad)
    world.turn()
    assert result(file) == ("expired", None)
    assert world.heard == [] and not (world.folder / f"{CIRCLE}.runs").exists()


@pytest.mark.parametrize("off", [-600, 600])
def test_a_wrong_machine_clock_changes_nothing(world, off):
    world.session("ada", member="ada")
    late, good = world.lay("resume", left=10, age=11, clock_off=off), None
    world.turn()
    good = world.lay("resume", left=10, clock_off=off)
    world.turn(5)
    assert result(late) == ("expired", None) and result(good) == ("done", None)


def test_a_maintenance_counts_from_the_tap(world):
    world.session("ada", member="ada")
    tap = world.now - 480
    file = world.lay("maintenance", "30", left=180, age=60, clock_off=600)
    world.turn()
    until = datetime.fromtimestamp(tap + 1800, timezone.utc).strftime("%Y-%m-%d %H:%MZ")
    assert result(file) == ("done", None) and f"until {until}" in world.heard[0][1]


def test_a_maintenance_that_is_over_does_not_start(world):
    world.session("ada", member="ada")
    file = world.lay("maintenance", "10", left=0, age=0)
    world.turn()
    assert result(file) == ("expired", None) and world.heard == []


@pytest.mark.parametrize(
    ("bad", "detail"),
    [
        ({"command": "reboot"}, "unreadable"),
        ({"command": ["state"]}, "unreadable"),
        ({"option": "5"}, "unreadable"),
        ({"text": "rm -rf"}, "unreadable"),
        ({"target": {"kind": "session", "key": "x"}}, "unreadable"),
        ({"version": "9.9.9"}, "unreadable"),
        ({"client_command_id": "c-1"}, "unreadable"),
        ({"created_at": "yesterday"}, "unreadable"),
    ],
)
def test_what_the_table_does_not_know_is_refused(world, bad, detail):
    world.session("ada", member="ada")
    file = world.lay(**{"command": "state", **bad})
    world.turn()
    assert result(file) == ("refused", detail) and world.heard == []


def test_a_command_that_is_not_offered_is_refused(world):
    world.session("ada", member="ada")
    world.offers = ["state"]
    file = world.lay("resume")
    world.turn()
    assert result(file) == ("refused", None) and world.heard == []


def test_a_config_half_written_refuses_nothing(world):
    world.session("ada", member="ada")
    config = world.root / ".weside" / "config.json"
    whole = config.read_text()
    config.write_text(whole[:20])
    file = world.lay("resume")
    world.turn()
    assert result(file) is None and world.heard == []
    config.write_text(whole)
    world.turn(61)
    world.turn(1)
    assert result(file) == ("done", None) and len(world.heard) == 1
    world.config({"weside": {"circle_id": CIRCLE}})  # the crew took its events back
    file = world.lay("resume")
    world.turn()
    assert result(file) == ("refused", None)


# --- AC 11: who gets `resume`, and in which order -------------------------------------------------


def test_resume_goes_to_those_that_stand_in_order(world):
    for n in range(3):
        world.session(f"c-{n}")
    masters = [world.session(f"m-{n}", role="master") for n in range(3)]
    ada = world.session("ada", member="ada")
    world.session("busy", state="busy", activity="working")
    world.session("rest", activity="parked")
    file = world.lay("resume")
    world.turn()
    assert sorted(world.lines()) == sorted([ada, *masters[:2]])
    world.turn(10)
    assert len(world.heard) == 3
    world.turn(20)
    assert len(world.heard) == 6 and masters[2] in world.lines()
    assert result(file) is None
    world.turn(30)
    assert len(world.heard) == 7 and result(file) == ("done", None)
    reach = world.reach(file)
    assert "busy" not in reach and reach["rest"]["missed"] == "parked"
    assert next(iter(reach)) == "ada"


# --- AC 8: each reason a session was not reached ---------------------------------------------------


def test_each_reason_a_session_was_not_reached(world):
    world.session("ada", member="ada")
    world.session("silent", tail=False)
    world.session("rest", activity="parked", tail=False)
    start = world.now
    old, lost = world.session("old"), world.session("lost")
    past = world.session("past")
    file = world.lay("maintenance", "60")
    world.documents()
    world.beat()
    world.applier.turn(world.board)
    world.poller.orders()
    rows = {r["fields"]["session_id"]: r for r in ep.read_rows(world.events / "events.jsonl")}
    # a tail of an older version writes neither the object nor the session
    ledger = world.events / "ledger.jsonl"
    ep.append_rows(ledger, [{"id": rows[old]["id"], "delivered": False, "reason": "not routed"}])
    # one that knows the kind, but not this name of the table
    ep.append_rows(ledger, [{"id": rows[past]["id"], "delivered": False, "reason": "unreadable"}])
    del world.tails["old"], world.tails["lost"], world.tails["past"]
    world.beat()
    world.turn(20)
    reach = world.reach(file)
    assert {n: s["missed"] for n, s in reach.items()} == {
        "ada": None,
        "silent": "no_channel",
        "rest": "parked",
        "old": "old_version",
        "past": "old_version",
        "lost": None,
    }
    assert reach["ada"]["arrived_at"] == es.iso(start) and result(file) is None
    world.turn(320)
    assert world.reach(file)["lost"]["missed"] == "not_delivered"
    assert result(file) == ("done", None) and lost not in world.lines()


def test_a_session_after_clear_is_reached_under_its_new_id(world):
    sid = world.session("ada", member="ada")
    world.items[CIRCLE][0]["key"] = "sid-new-0000"
    tail = world.tails["ada"]
    et.session_file(world.events, tail.key).write_text("sid-new-0000")
    file = world.lay("resume")
    world.turn()
    assert len(world.heard) == 1 and result(file) == ("done", None)
    assert sid not in json.dumps(world.reach(file))


def test_state_ends_when_each_session_wrote_its_line(world):
    """Else the page would stop asking before anybody could answer."""
    world.session("ada", member="ada")
    world.session("m-1", role="master")
    file = world.lay("state")
    world.turn()
    world.turn(60)
    assert result(file) is None
    facts = {"written_by": "sid-ada-0000"}
    text = {"kind": "member_state", "key": "ada", "facts": facts, "written_at": es.iso(world.now)}
    world.items[CIRCLE].append(text)
    world.turn(1)
    assert result(file) is None
    world.items[CIRCLE][1]["facts"]["said_at"] = es.iso(world.now)
    world.turn(1)
    assert result(file) == ("done", None)


def test_a_silent_state_ends_with_its_time(world):
    world.session("ada", member="ada")
    file = world.lay("state")
    world.turn()
    world.turn(598)
    assert result(file) is None
    world.turn(3)
    assert result(file) == ("done", None)


# --- AC 13, 14: replies ---------------------------------------------------------------------------


def test_a_restart_is_prepared_when_each_session_is_ready(world):
    ada, m = world.session("ada", member="ada"), world.session("m-1", role="master")
    file = world.lay("prepare_restart")
    world.turn()
    assert "command-reply" in world.heard[0][1] and "then go on" in world.heard[0][1]
    for sid, word in ((ada, "3"), (ada, "yes"), ("sid-foreign", "ready"), (None, "ready")):
        with pytest.raises(cc.ReplyError):
            cc.reply(world.folder, file.stem, sid, word, world.now)
    with pytest.raises(cc.ReplyError):
        cc.reply(world.folder, str(uuid.uuid4()), ada, "ready", world.now)
    world.mp.chdir(world.root)
    world.mp.setenv("CLAUDE_CODE_SESSION_ID", ada)
    assert boardlib.main(["command-reply", file.stem, "soon"]) == 1
    assert boardlib.main(["command-reply", file.stem, "ready"]) == 0
    assert not world.board.exists()
    world.turn(1)
    assert result(file) is None and world.reach(file)["ada"]["reply"] == "ready"
    world.turn(1799)
    assert result(file) == ("done", None)
    # the last word is not lost behind the result
    cc.reply(world.folder, file.stem, m, "ready", world.now)
    world.turn(1)
    assert world.reach(file)["m-1"]["reply"] == "ready"
    world.turn(3700)
    assert cc.reach(world.folder, CIRCLE, world.now) == {}


@pytest.mark.parametrize(("hr", "to"), [("runs", "eve"), ("parked", "ada"), ("gone", "ada")])
def test_a_retros_end_goes_to_one_session_once(world, hr, to):
    sids = {"ada": world.session("ada", member="ada"), "m-1": world.session("m-1", role="master")}
    if hr != "gone":
        facts = {"activity": "parked"} if hr == "parked" else {}
        sids["eve"] = world.session("eve", member="eve", **facts)
    file = world.lay("retro", "waits")
    world.turn()
    assert "What do you keep waiting for?" in world.heard[0][1]
    cc.reply(world.folder, file.stem, sids["ada"], "3", world.now)
    if hr == "runs":
        cc.reply(world.folder, file.stem, sids["eve"], "nothing", world.now)
    count = len(world.heard)
    world.turn(2999)
    assert result(file) is None and len(world.heard) == count
    world.turn(1)
    world.turn(30)
    [(sid, text)] = world.heard[count:]
    assert sid == sids[to] and text.endswith("no release.")
    assert "No answer from: m-1." in text and ("wake one" in text) == (to == "ada")
    assert result(file) == ("done", None)
    reach = world.reach(file)
    assert (reach["ada"]["reply"], reach["m-1"]["reply"]) == (3, None)
    assert hr != "runs" or reach["eve"]["reply"] == 0


def test_a_retros_end_is_not_told_to_a_second_session_after_a_stop(world):
    """The first one is gone when the collector is back, so the coordinator would be the next."""
    eve, ada = world.session("eve", member="eve"), world.session("ada", member="ada")
    file = world.lay("retro", "waits")
    world.turn()
    for sid in (eve, ada):
        cc.reply(world.folder, file.stem, sid, "1", world.now)
    real = cc._lay_order

    def dies(*args):
        real(*args)
        world.poller.orders()
        world.beat()
        raise DiedError

    world.mp.setattr(cc, "_lay_order", dies)
    with pytest.raises(DiedError):
        world.turn(5)
    world.mp.setattr(cc, "_lay_order", real)
    world.items[CIRCLE] = [i for i in world.items[CIRCLE] if i["key"] != eve]
    world.start()
    for _ in range(3):
        world.turn(5)
    ended = [sid for sid, text in world.heard if text.startswith("command retro_end ")]
    assert ended == [eve] and result(file) == ("done", None)


def test_a_retro_nobody_heard_tells_nobody(world):
    world.session("m-1", role="master", tail=False)
    world.session("ada", member="ada", activity="parked")
    file = world.lay("retro", "drop")
    world.turn()
    world.turn(30)
    assert result(file) == ("done", None) and world.heard == []


# --- AC 15: the update ----------------------------------------------------------------------------


def git(path, *args) -> str:
    argv = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args]
    return subprocess.run(argv, cwd=path, check=True, capture_output=True, text=True).stdout


class Update:
    """The world on the real clock, its crew file merged into the branch of a remote."""

    def __init__(self, world):
        self.world, self.tools = world, world.tmp / "tools"
        self.tools.mkdir()
        world.clock = time.time
        world.now = time.time()
        self.remote = world.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        git(world.root, "init", "-q", "-b", "main")
        git(world.root, "remote", "add", "origin", str(self.remote))
        world.events = ep.events_dir(world.root)  # a crew in a repo is told by its remote
        world.start()

    def write(self, *tools, crew=None) -> None:
        doc = {**CREW, "commands": {"update": list(tools)}, **(crew or {})}
        self.world.crew_file.write_text(json.dumps(doc))

    def merge(self, *tools) -> None:
        self.write(*tools)
        git(self.world.root, "add", "-A")
        git(self.world.root, "commit", "-qm", "x")
        git(self.world.root, "push", "-q", "origin", "main")

    def tool(self, name="app", body="", version="1.0.0") -> dict:
        """A tool whose update runs `body`, a shell script; its version is a file's content."""
        held, run = self.tools / f"{name}.version", self.tools / f"{name}.sh"
        held.write_text(f"{version}\n")
        run.write_text(f"#!/bin/sh\n{body}\n")
        run.chmod(0o755)
        return {"name": name, "run": str(run), "version": f"cat {held}"}

    def finish(self, file, seconds=30) -> None:
        end = time.time() + seconds
        while result(file) is None and time.time() < end:
            self.world.now = time.time()
            self.world.applier.turn(self.world.board)
            time.sleep(0.05)

    def versions(self, file) -> list:
        return cc.reach(self.world.folder, CIRCLE, time.time())[file.stem]["versions"]


@pytest.fixture
def update(world):
    return Update(world)


def test_an_update_runs_the_merged_lines_in_a_clean_environment(update):
    update.world.mp.setenv("ACME_SECRET", "s3cret")
    mark = update.tools / "ran"
    good = update.tool(
        "app", f"env > {mark}; pwd >> {mark}; echo 1.1.0 > {update.tools}/app.version"
    )
    bad = update.tool("lib", "echo oops; exit 3", version="error: /opt/lib is away")
    update.merge(good, bad)
    evil = update.tools / "evil"
    update.write(update.tool("app2", f"touch {evil}"))  # only in the working tree
    file = update.world.lay("update")
    update.world.turn()
    update.finish(file)
    assert result(file) == ("done", None)
    assert update.versions(file) == [
        {"name": "app", "before": "1.0.0", "after": "1.1.0", "failed": False},
        {"name": "lib", "before": None, "after": None, "failed": True},
    ]
    assert not evil.exists()
    seen = mark.read_text()
    assert "s3cret" not in seen and "TOKEN" not in seen and "WE_STATE_DIR" not in seen
    assert str(update.world.root) not in seen  # not in the checkout, whose branch changes
    assert update.world.heard == []


def test_an_update_outlives_the_collector_and_its_group(update):
    """The collector's launcher ends it with its whole process group, also because of this update."""
    go, ran = update.tools / "go", update.tools / "ran"
    body = f"while [ ! -e {go} ]; do sleep 0.05; done; echo x >> {ran}; echo 2.0 > {update.tools}/app.version"
    update.merge(update.tool("app", body))
    file = update.world.lay("update")
    update.world.documents()
    script = (
        "import sys, time\n"
        f"sys.path.insert(0, {str(HERE)!r})\n"
        "from pathlib import Path\n"
        "import crew_answers as ca, crew_commands as cc\n"
        f"ca.cd.document_id = lambda: {MACHINE!r}\n"
        f"folder = Path({str(update.world.folder)!r})\n"
        f"commands = cc.Commands(folder, Path({str(update.world.root)!r}), print)\n"
        "ca.Applier(folder, print, commands=commands).turn(folder / 'board.json')\n"
        "print('started', flush=True)\n"
        "time.sleep(60)\n"
    )
    collector = subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, start_new_session=True
    )
    assert "started" in collector.stdout.readline()
    os.killpg(collector.pid, signal.SIGKILL)
    collector.wait()
    collector.stdout.close()
    update.world.applier.turn(update.world.board)
    assert result(file) is None  # it runs on
    go.touch()
    update.finish(file)
    assert result(file) == ("done", None)
    assert update.versions(file)[0]["after"] == "2.0" and ran.read_text() == "x\n"


def test_an_update_that_died_is_not_run_again(update):
    """Its process alone was killed; the tool runs on, and the run is open until that ends."""
    ran, go = update.tools / "ran", update.tools / "go"
    body = f"echo x >> {ran}; echo 1.5 > {update.tools}/app.version; kill -9 $PPID"
    body += f"\nwhile [ ! -e {go} ]; do sleep 0.05; done"
    update.merge(update.tool("app", body))
    file = update.world.lay("update")
    update.world.turn()
    update.finish(file, seconds=1)
    assert ran.exists() and result(file) is None
    go.touch()
    update.finish(file)
    assert result(file) == ("unknown", None)
    assert update.versions(file) == [
        {"name": "app", "before": "1.0.0", "after": "1.5", "failed": None}
    ]
    file.with_name(f"{file.stem}.result.json").unlink()
    update.world.start()
    update.finish(file)
    assert result(file) == ("unknown", None) and ran.read_text() == "x\n"


def test_a_service_an_update_started_does_not_hold_its_run_open(update):
    """It inherited the lock and lives on; the update's process is gone, so only the time ends it."""
    pid = update.tools / "service"
    body = f"setsid sleep 60 & echo $! > {pid}; kill -9 $PPID"
    update.merge(update.tool("app", body))
    update.world.mp.setitem(cc.TABLE, "update", cc.TABLE["update"]._replace(lasts_s=1))
    update.world.mp.setattr(cc, "VERSION_S", 0.5)
    file = update.world.lay("update")
    update.world.turn()
    update.finish(file, seconds=0.5)
    path = update.world.folder / f"{CIRCLE}.runs" / file.name
    try:
        assert result(file) is None and cc._held(path)
        update.finish(file)
        assert result(file) == ("unknown", None) and cc._held(path)
    finally:
        os.kill(int(pid.read_text()), signal.SIGKILL)


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_stop_around_the_launch_runs_no_second_update(update, when):
    ran = update.tools / "ran"
    update.merge(update.tool("app", f"echo x >> {ran}"))
    file, real = update.world.lay("update"), cc._launch

    def dies(*args):
        if when == "after":
            real(*args)
        raise DiedError

    update.world.mp.setattr(cc, "_launch", dies)
    with pytest.raises(DiedError):
        update.world.turn()
    update.world.mp.setattr(cc, "_launch", real)
    update.world.start()
    update.finish(file)
    assert result(file) == (("unknown", None) if when == "before" else ("done", None))
    assert ran.exists() == (when == "after") and (not ran.exists() or ran.read_text() == "x\n")


def test_an_update_that_hangs_ends_with_its_children(update):
    child, never = update.tools / "child", update.tools / "never"
    hangs = update.tool("app", f"sleep 300 & echo $! > {child}; wait")
    update.merge(hangs, update.tool("lib", f"touch {never}"))
    update.world.mp.setitem(cc.TABLE, "update", cc.TABLE["update"]._replace(lasts_s=2))
    file = update.world.lay("update")
    update.world.turn()
    update.finish(file)
    assert result(file) == ("done", None)
    assert [v["failed"] for v in update.versions(file)] == [True, True] and not never.exists()
    pid = int(child.read_text())
    for _ in range(100):
        stat = Path(f"/proc/{pid}/stat")
        if not stat.exists() or stat.read_text().rpartition(")")[2].split()[0] == "Z":
            break
        time.sleep(0.05)
    else:
        pytest.fail("the update's child still runs")


@pytest.mark.parametrize("breaks", ["remote", "file"])
def test_an_update_whose_merged_lines_are_not_readable_runs_nothing(update, breaks):
    ran = update.tools / "ran"
    tool = update.tool("app", f"touch {ran}")
    update.merge(tool)
    if breaks == "remote":
        update.remote.rename(update.world.tmp / "away")
    else:
        update.world.crew_file.write_text("{half")
        git(update.world.root, "commit", "-qam", "x")
        git(update.world.root, "push", "-q", "origin", "main")
        update.write(tool)
    file = update.world.lay("update")
    update.world.turn()
    assert result(file) == ("refused", "update_unreadable")
    assert not ran.exists() and not (update.world.folder / f"{CIRCLE}.runs").exists()


# --- AC 1, 15: what is offered --------------------------------------------------------------------


def test_what_the_machine_offers(update):
    world = update.world
    world.session("ada", member="ada")
    world.session("busy", role="master", state="busy")
    world.session("rest", activity="parked")
    world.session("silent", tail=False)
    world.session("w-1", role="worker")
    update.merge()
    world.beat()

    def offer(circle=CIRCLE):
        place = cc.place_of(world.crew_file, cc.crew_mod.load(world.crew_file))
        return cc.offer(place, world.items[circle], circle == CIRCLE)

    found = {c["name"]: c for c in offer()}
    assert [*found] == ["state", "resume", "maintenance", "prepare_restart", "retro"]
    assert (found["state"]["reaches"], found["resume"]["reaches"]) == (2, 1)
    assert found["maintenance"]["options"] == ["10", "30", "60"]
    assert found["retro"]["options"] == ["waits", "drop", "unwritten"]
    answered = {n: c["answered_by"] for n, c in found.items()}
    assert answered["state"] == "line" and answered["retro"] == "reply"
    assert answered["resume"] is None
    update.write(update.tool())  # not merged yet
    assert "update" not in {c["name"] for c in offer()}
    update.merge(update.tool())
    last = offer()[-1]
    assert (last["name"], last["answered_by"], last["reaches"]) == ("update", "versions", 0)
    assert "update" not in {c["name"] for c in offer(FOREIGN)}
    world.config({"weside": {"circle_id": CIRCLE}})
    assert [c["name"] for c in offer()] == ["update"]


def test_old_runs_go(world):
    world.session("ada", member="ada")
    file = world.lay("prepare_restart")
    world.turn()
    cc.reply(world.folder, file.stem, "sid-ada-0000", "ready", world.now)
    world.turn(1)
    runs = world.folder / f"{CIRCLE}.runs"
    assert result(file) == ("done", None) and len(list(runs.iterdir())) == 2
    file.unlink()
    for path in [*runs.iterdir(), *(world.events / "orders").iterdir()]:
        os.utime(path, (world.now, world.now))
    world.turn(31 * 86400)
    assert list(runs.iterdir()) == [] and world.orders() == []


def test_the_merged_crew_is_read_on_a_default_branch_by_another_name(tmp_path):
    root = tmp_path / "repo"
    (root / ".weside").mkdir(parents=True)
    (root / ".weside" / "crew.json").write_text(json.dumps(CREW))

    def git(*args):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "-C", str(root), *who, *args], check=True, capture_output=True)

    git("init", "-q", "-b", "develop")
    git("add", ".weside/crew.json")
    git("commit", "-qm", "crew")
    git("update-ref", "refs/remotes/origin/develop", "HEAD")
    git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    crew = cc.merged_crew(root / ".weside" / "crew.json", fetch=False)
    assert crew and crew["roles"] == CREW["roles"]


# --- a companion asks for its session's state ------------------------------------------------------


def ask(world, member="ada", left=600, **more) -> Path:
    """An entry `state_request` as weside hands it over."""
    fields = {"command": "absent", "option": "absent", "client_command_id": "absent"}
    fields.update(kind="state_request", target={"kind": "member_state", "key": member})
    return world.lay(left=left, **{**fields, "author": {"role": "companion"}, **more})


def text_of(world, member, sid) -> None:
    facts = {"name": member, "written_by": sid}
    world.items[CIRCLE].append({"kind": "member_state", "key": member, "facts": facts, "text": {}})


def members(world, **running) -> None:
    """The document's `members`, as the collector writes them beside the items."""
    real = world.documents

    def documents():
        real()
        path = world.folder / f"{CIRCLE}.json"
        rows = [{"key": k, "running": v} for k, v in running.items()]
        path.write_text(json.dumps({**json.loads(path.read_text()), "members": rows}))

    world.documents = documents


def test_a_request_puts_one_line_into_the_session_that_wrote_last(world):
    """Red arms: both sessions of the member, or the busier one, get it; the text is waited for."""
    world.session("ada-new", member="ada", state="busy")
    wrote = world.session("ada-old", member="ada", said_at=stamp(world.now - 9000))
    world.session("eve", member="eve", state="busy")
    text_of(world, "ada", wrote)
    members(world, ada=True, eve=True)
    file = ask(world)
    world.turn()
    world.turn(1)
    assert world.lines() == [wrote]
    assert world.heard[0][1] == cc.routes_mod.order_line(
        {"kind": es.COMMAND, "object": file.stem, "fields": {"command": "state_request"}}
    )
    assert result(file) == ("arrived", None)
    at = json.loads(file.with_name(f"{file.stem}.result.json").read_text())["at"]
    assert es.epoch(at) == world.now - 1  # when the line went in, not when the result was written
    assert (
        cc.reach(world.folder, CIRCLE, world.now) == {}
    )  # no command: the app shows no page of it


@pytest.mark.parametrize("wrote", [None, "sid-gone-0000"])
def test_without_a_running_writer_the_most_recently_active_session_gets_it(world, wrote):
    world.session("ada-1", member="ada", said_at=stamp(world.now - 60))
    late = world.session("ada-2", member="ada", since=stamp(world.now - 5))
    world.session("ada-3", member="ada")
    if wrote:
        text_of(world, "ada", wrote)
    members(world, ada=True)
    ask(world)
    world.turn()
    assert world.lines() == [late]


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("step", STEPS, ids=lambda s: s[1])
def test_a_request_gives_one_line_at_most_whatever_step_it_dies_at(world, step, when):
    world.session("ada", member="ada")
    members(world, ada=True)
    file = ask(world)
    (owner, name), seen = step, []
    real = getattr(owner, name)

    def dies(*args, **kwargs):
        seen.append(1)
        if len(seen) > 1:
            return real(*args, **kwargs)
        if when == "after":
            real(*args, **kwargs)
        raise DiedError

    world.mp.setattr(owner, name, dies)
    for _ in range(6):
        try:
            world.turn(20)
        except DiedError:
            world.start()
    assert seen and len(world.heard) <= 1
    assert result(file) == (("arrived" if world.heard else "unknown"), None)
    # the entry comes again, its result long gone: the same answer and no second line
    first, count = result(file), len(world.heard)
    file.with_name(f"{file.stem}.result.json").unlink()
    os.utime(file, (world.now, world.now))
    world.start()
    world.turn(1)
    world.turn(1)
    assert len(world.heard) == count and result(file) == first


@pytest.mark.parametrize(
    ("how", "detail"),
    [
        ("gone", "not_running"),
        ("stranger", "not_running"),
        ("parked", "parked"),
        ("no tail", "no_channel"),
        ("no events", "no_channel"),
    ],
)
def test_a_request_that_reaches_nobody_says_why_at_once(world, how, detail):
    if how in ("parked", "no tail", "no events"):
        facts = {"activity": "parked"} if how == "parked" else {}
        world.session("ada", member="ada", tail=how == "parked", **facts)
    if how == "no events":
        world.config({"weside": {"circle_id": CIRCLE}})
    members(world, **({} if how == "stranger" else {"ada": how != "gone"}))
    file = ask(world)
    world.turn()
    assert world.heard == [] and result(file) == ("not_reached", detail)


def test_an_older_tail_and_a_silent_one_are_told_apart(world):
    world.session("ada", member="ada")
    world.session("eve", member="eve")
    members(world, ada=True, eve=True)
    old, silent = ask(world), ask(world, "eve")
    world.mp.setattr(world.tails["ada"], "command", lambda _row, _now: "unreadable")
    world.beat()
    world.mp.setattr(world.tails["eve"], "cycle", world.tails["eve"].write_presence)
    for _ in range(3):
        world.turn(20)
    assert result(old) == ("not_reached", "old_version") and result(silent) is None
    for _ in range(16):
        world.turn(20)
    assert result(silent) == ("not_reached", "not_delivered") and world.heard == []


def test_a_request_waits_while_nobody_can_tell_whether_the_session_runs(world):
    """Red arm: `not_running`, which weside would pass on to the owner as a fact."""
    members(world, ada=None)
    file, other = ask(world), ask(world, left=100)
    world.turn()
    world.turn(61)
    assert result(file) is None
    sid = world.session("ada", member="ada")
    members(world, ada=True)
    world.turn(60)
    world.turn(1)
    assert world.lines() == [sid] and result(file) == ("arrived", None)
    assert result(other) == ("expired", None)


@pytest.mark.parametrize("off", [-7200, 0, 7200])
def test_a_requests_time_is_wesides_and_never_this_clocks(world, off):
    """Red arm: `expires_at` against the machine's clock."""
    world.session("ada", member="ada")
    members(world, ada=True)
    good, late = ask(world, left=90, clock_off=off), ask(world, left=90, age=91, clock_off=off)
    world.turn()
    world.turn(1)
    assert len(world.heard) == 1
    assert (result(good), result(late)) == (("arrived", None), ("expired", None))


def test_a_requests_line_goes_out_within_what_is_left_of_it(world):
    """Red arm: the five minutes of a command, for a request that has one left."""
    world.session("ada", member="ada")
    members(world, ada=True)
    short, whole = ask(world, left=60), ask(world)
    world.turn(polls=False)
    for file, left in ((short, 60), (whole, ep.ORDER_LATE_S)):
        order = json.loads((world.events / "orders" / file.name).read_text())
        (to,) = order.pop("sessions")
        assert es.epoch(to["latest"]) == world.now + left
        assert order == {"command": "state_request"}
    world.turn(61)
    assert len(world.heard) == 1  # the short one is over


@pytest.mark.parametrize(
    "bad",
    [
        {"text": "Merge it."},
        {"command": "state"},
        {"room": 5},
        {"target": None},
        {"target": {"kind": "session", "key": "ada"}},
        {"target": {"kind": "member_state", "key": "ada", "note": "x"}},
        {"target": {"kind": "member_state", "key": ""}},
        {"entry_id": str(uuid.uuid4())},
        {"created_at": "soon"},
    ],
    ids=lambda b: next(iter(b)),
)
def test_a_request_with_anything_beside_its_target_is_refused(world, bad):
    world.session("ada", member="ada")
    members(world, ada=True)
    file = ask(world, **bad)
    world.turn()
    assert world.heard == [] and result(file) == ("refused", "unreadable")
    assert "Merge" not in " ".join(world.log)


def test_a_request_whose_board_moved_is_withdrawn(world):
    world.session("ada", member="ada")
    members(world, ada=True)
    file = ask(world)
    world.turn(polls=False)
    (world.entries / "stopped").mkdir()
    file.rename(world.entries / "stopped" / file.name)
    world.turn()
    assert world.heard == [] and world.orders() == []
    assert world.run(file)["result"] == "unknown"


def test_a_request_is_no_command(world):
    world.session("ada", member="ada")
    world.beat()
    place = cc.place_of(world.crew_file, cc.crew_mod.load(world.crew_file))
    assert "state_request" not in {c["name"] for c in cc.offer(place, world.items[CIRCLE], True)}
    file = world.lay("state_request")
    world.turn()
    assert world.heard == [] and result(file) == ("refused", "unreadable")


def test_a_session_that_can_be_reached_goes_before_the_one_that_wrote_last(world):
    """Red arm: `parked` or `no_channel` for a member with another session that listens."""
    wrote = world.session("ada-old", member="ada", activity="parked")
    world.session("ada-busy", member="ada", state="busy", tail=False)
    here = world.session("ada-new", member="ada")
    text_of(world, "ada", wrote)
    members(world, ada=True)
    file = ask(world)
    world.turn()
    world.turn(1)
    assert world.lines() == [here] and result(file) == ("arrived", None)


def test_a_line_that_went_in_at_the_last_moment_counts_as_arrived(world):
    """Red arm: the run ends with the request's time, before the tail's row can be read."""
    world.session("ada", member="ada")
    members(world, ada=True)
    file = ask(world, left=60)
    world.turn(polls=False)
    tail = world.tails["ada"]
    world.now += 59
    tail.write_presence()
    world.poller.orders()
    row = ep.read_rows(world.events / "events.jsonl")[-1]
    assert tail.command(row, world.now) == "delivered"
    world.now += 2
    world.applier.turn(world.board)
    assert result(file) is None  # its time is over, the tail's word is not in yet
    said = {"id": row["id"], "delivered": True, "delivered_at": stamp(world.now - 2)}
    ep.append_rows(world.events / "ledger.jsonl", [{**said, "reason": "delivered"}])
    world.applier.turn(world.board)
    assert len(world.heard) == 1 and result(file) == ("arrived", None)


@pytest.mark.parametrize("how", ["just started", "cleared"])
def test_a_document_older_than_a_running_session_ends_no_request(world, how):
    """Red arm: `not_running` or `no_channel` for good, from a document written a moment too early."""
    sid = world.session("ada", member="ada")
    if how == "just started":
        row = world.items[CIRCLE].pop()
        members(world, ada=False)
    else:
        world.items[CIRCLE][0]["key"] = "sid-before-0000"
        members(world, ada=True)
    file = ask(world)
    world.turn()
    assert world.heard == [] and result(file) is None
    if how == "just started":
        world.items[CIRCLE].append(row)
        members(world, ada=True)
    else:
        world.items[CIRCLE][0]["key"] = sid
    world.turn(61)
    world.turn(1)
    assert world.lines() == [sid] and result(file) == ("arrived", None)


def test_a_request_lapses_also_while_the_crew_file_cannot_be_read(world):
    world.session("ada", member="ada")
    members(world, ada=True)
    file = ask(world, left=100)
    world.crew_file.write_text("{")
    world.turn()
    assert result(file) is None
    world.turn(101)
    assert result(file) == ("expired", None) and world.heard == []
