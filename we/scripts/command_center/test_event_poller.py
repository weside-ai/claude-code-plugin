"""event_poller.py: one poller per project (AC 6), its environment, state and heartbeat."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import event_poller as ep  # noqa: E402
import event_routes  # noqa: E402
import event_sources as es  # noqa: E402
import plugin_install  # noqa: E402
import test_event_routes as ter  # noqa: E402  (its crew and project builder)

SCRIPT = HERE / "event_poller.py"


def env_for(tmp: Path) -> dict:
    return {
        "HOME": str(tmp),
        "PATH": os.environ["PATH"],
        "WE_STATE_DIR": str(tmp / "state"),
        "CLAUDE_CODE_MESSAGING_TOKEN": "secret-token",
        "CLAUDE_CODE_MESSAGING_SOCKET": str(tmp / "sock"),
        "CLAUDE_CONFIG_DIR": str(tmp / "cfg"),
    }


def wait_for(predicate, timeout: float = 10.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_one_poller_per_project(tmp_path):
    """Two starts at once leave one poller; a second `run` exits on the held lock."""
    root = ter.project(tmp_path)
    env = env_for(tmp_path)
    folder = ep.events_dir(root, env)
    starts = [
        subprocess.Popen(
            [sys.executable, str(SCRIPT), "ensure", "--from", str(root)],
            env=env,
            stdout=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    said = [p.communicate(timeout=30)[0].strip() for p in starts]
    started = [s for s in said if s.startswith("events: poller ") and s.endswith(" started")]
    assert started, said
    pids = [int(s.split()[2]) for s in started]
    try:
        assert wait_for(lambda: ep.lock_held(folder))
        assert wait_for((folder / "heartbeat.json").exists)
        # a start that lost the race exits on the lock; the winner keeps running
        assert wait_for(lambda: sum(1 for p in pids if _alive(p)) == 1)
        assert ep.ensure(root, env) == "events: poller runs"
        second = subprocess.run(
            [sys.executable, str(SCRIPT), "run", "--root", str(root), "--rounds", "1"],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert (second.returncode, second.stderr.strip()) == (
            0,
            "events: another poller holds the lock",
        )
        once = subprocess.run(
            [sys.executable, str(SCRIPT), "once", "--from", str(root)],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert once.returncode == 1
        winner = next(p for p in pids if _alive(p))
        environ = Path(f"/proc/{winner}/environ")
        if environ.exists():
            names = {kv.split("=", 1)[0] for kv in environ.read_bytes().decode().split("\0") if kv}
            assert not any(n.startswith("CLAUDE") for n in names)
            assert names <= set(ep.KEEP_ENV)
    finally:
        for pid in pids:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGTERM)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie child of a finished start counts as gone
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


def test_clean_env_keeps_home_path_lang_and_the_state_dir_only(tmp_path):
    env = env_for(tmp_path)
    env["GH_TOKEN"] = "x"
    assert ep.clean_env(env) == {
        "HOME": str(tmp_path),
        "PATH": os.environ["PATH"],
        "WE_STATE_DIR": str(tmp_path / "state"),
        "LANG": "C.UTF-8",
    }


def test_ensure_is_off_without_an_events_block(tmp_path):
    root = tmp_path / "repo"
    (root / ".weside").mkdir(parents=True)
    (root / ".weside" / "config.json").write_text(json.dumps({"stack": []}))
    assert ep.ensure(root, env_for(tmp_path)) == "events: off (no events: block)"


def test_once_writes_state_and_heartbeat(tmp_path):
    root = ter.project(tmp_path)
    env = env_for(tmp_path)
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "once", "--from", str(root)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    beat = json.loads(out.stdout)
    assert beat["routes"]["release_pr_blocked"] == ["tester"] and beat["interval_s"] == 300
    folder = ep.events_dir(root, env)
    assert json.loads((folder / "state.json").read_text())["seq"] == 0
    status = subprocess.run(
        [sys.executable, str(SCRIPT), "status", "--from", str(root)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert "route release_pr_blocked -> tester" in status.stdout
    path = subprocess.run(
        [sys.executable, str(SCRIPT), "path", "--delta", "--from", str(root)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert path.stdout.strip() == str(folder / "delta.jsonl")


def test_sessions_source_runs_on_its_own_interval(tmp_path):
    """The loop ticks at the sessions interval (60 s); GitHub and the local checks keep theirs
    (300 s): over five minutes six samples of the sessions, two main rounds."""
    root = ter.project(tmp_path, {})
    config = root / ".weside" / "config.json"
    config.write_text(
        json.dumps(
            {
                "events": {
                    "sources": {"sessions": {"interval_s": 60}},
                    "local_checks": ["true"],
                    "routes": {},
                }
            }
        )
    )
    now = [ter.NOW]
    samples: list[float] = []
    calls = ter.Calls()

    def sessions():
        samples.append(now[0])
        return []

    p = ep.Poller(
        root, tmp_path / "events", clock=lambda: now[0], run=calls, env={}, sessions=sessions
    )
    beats = []
    for _ in range(6):
        beats.append(p.round())
        now[0] += 60
    assert len(samples) == 6
    assert len([a for a in calls.argv if a[:2] == ["sh", "-c"]]) == 2
    assert {b["interval_s"] for b in beats} == {60}
    assert beats[0]["poll_interval_s"] == 300 and beats[0]["sessions_interval_s"] == 60


# --- the epic's master (epic_master) and the owner report -------------------------------------


EVENTS = HERE / "fixtures" / "events"
NOW = ter.NOW
MASTER_ROUTES = {
    "main_red": {"to": ["epic_master", "machinery"]},
    "pr_checks_red": {"to": ["epic_master"]},
}


def marker_red(run: int = 9001) -> es.Event:
    return es.Event(
        "main_red",
        f"marker:acme/app:{run}",
        f"run:{run}",
        es.iso(NOW - 120),
        {
            "repo": "acme/app",
            "sha": "abc1234",
            "failing": ["tests/test_a.py::test_one", "tests/test_b.py::test_two[x]"],
            "unreadable": False,
            "run_id": run,
            "epics": ["ACME-3215"],
            "origin": "marker",
        },
    )


def crew_board(tmp: Path, monkeypatch, drop: str | None = None) -> Path:
    state = tmp / "state"
    state.mkdir(exist_ok=True)
    monkeypatch.setenv("WE_STATE_DIR", str(state))
    board = json.loads((EVENTS / "board.json").read_text())
    board["sessions"] = [s for s in board["sessions"] if s["name"] != drop]
    (state / "board.json").write_text(json.dumps(board))
    shutil.copy(EVENTS / "board-tickets.json", state / "board-tickets.json")
    return state


def master_presence(folder: Path, name: str, sid: str) -> None:
    (folder / "presence").mkdir(parents=True, exist_ok=True)
    doc = {
        "name": name,
        "member": None,
        "session_id": sid,
        "roles": [],
        "parked": False,
        "heartbeat": NOW,
    }
    (folder / "presence" / f"{name}.json").write_text(json.dumps(doc))


def test_route_epic_master(tmp_path, monkeypatch):
    """The marker's epic reaches its running master with the owner in the line; without that
    master's board line one delta row names the epic and no other master gets a line."""
    root = ter.project(tmp_path, MASTER_ROUTES)
    folder = tmp_path / "events"
    crew_board(tmp_path, monkeypatch)
    master_presence(folder, "sock-master-1", "sid-master-1")
    master_presence(folder, "sock-master-2", "sid-master-2")
    master_presence(folder, "sock-owl", "sid-owl")  # a companion's line holding the story key
    ter.poller(tmp_path, root, [marker_red()], monkeypatch).round()
    (row,) = ter.rows(folder, "events.jsonl")
    assert row["to"] == [{"session": "sock-master-1", "as": "epic_master"}]
    assert ep.routes_mod.render(row) == (
        "main red acme/app · abc1234 · failing: tests/test_a.py::test_one, "
        "tests/test_b.py::test_two[x] · run https://github.com/acme/app/actions/runs/9001"
        " · owner kleinzeug-3215"
    )
    delta = ter.rows(folder, "delta.jsonl")
    assert [d["role"] for d in delta] == ["machinery"]  # no running machinery session

    other = tmp_path / "second"
    other.mkdir()
    root2 = ter.project(other, MASTER_ROUTES)
    folder2 = other / "events"
    crew_board(other, monkeypatch, drop="kleinzeug-3215")
    master_presence(folder2, "sock-master-2", "sid-master-2")
    ter.poller(other, root2, [marker_red()], monkeypatch).round()
    (row2,) = ter.rows(folder2, "events.jsonl")
    assert row2["to"] == []
    masters = [d for d in ter.rows(folder2, "delta.jsonl") if d["role"] == "epic_master"]
    assert [(d["epic"], d["reason"]) for d in masters] == [("ACME-3215", "no running master")]
    assert masters[0]["line"].endswith(" · owner delta: coordinator · ACME-3215")


def test_route_epic_master_from_a_story_key(tmp_path, monkeypatch):
    """A PR's story key → its epic over the ticket snapshot; a parked master gets no PR line (delta);
    a key nobody knows is `epic unknown` with the PR number."""
    root = ter.project(tmp_path, MASTER_ROUTES)
    folder = tmp_path / "events"
    state = crew_board(tmp_path, monkeypatch)
    master_presence(folder, "sock-master-1", "sid-master-1")

    def red(n: int, story: str) -> es.Event:
        return es.Event(
            "pr_checks_red",
            f"prred:acme/app#{n}:1",
            f"pr:acme/app#{n}",
            None,
            {"repo": "acme/app", "number": n, "story": story, "check": "test", "check_id": n},
        )

    ter.poller(tmp_path, root, [red(7, "ACME-3216"), red(9, "ZZZ-1")], monkeypatch).round()
    rows = {r["object"]: r for r in ter.rows(folder, "events.jsonl")}
    assert rows["pr:acme/app#7"]["to"] == [{"session": "sock-master-1", "as": "epic_master"}]
    (unknown,) = ter.rows(folder, "delta.jsonl")
    assert (unknown["reason"], unknown["pr"]) == ("epic unknown", 9)
    board = json.loads((state / "board.json").read_text())
    board["sessions"][0]["state"] = "parked"
    (state / "board.json").write_text(json.dumps(board))
    ter.poller(tmp_path, root, [red(8, "ACME-3216"), marker_red(9004)], monkeypatch).round()
    rows = {r["object"]: r for r in ter.rows(folder, "events.jsonl")}
    assert rows["pr:acme/app#8"]["to"] == []  # parked: the PR line goes to the delta
    assert rows["run:9004"]["to"] == [{"session": "sock-master-1", "as": "epic_master"}]


def test_a_queued_pr_run_without_a_story_takes_the_repo_hang_route(tmp_path, monkeypatch):
    """Red: a fork's queued pull request run (no story key) went to `epic_master` and landed in
    the coordinator's delta as `epic unknown`. Without a story it takes the `run_queued_long`
    route's targets; a run from an own branch with a key still goes to its epic's master."""
    routes = {**MASTER_ROUTES, "run_queued_long": {"to": ["machinery"]}}
    root = ter.project(tmp_path, routes)
    folder = tmp_path / "events"
    crew_board(tmp_path, monkeypatch)
    master_presence(folder, "sock-master-1", "sid-master-1")

    def hang(run: int, **extra) -> es.Event:
        fields = {"repo": "acme/app", "mins": 61, "event": "pull_request", "run_id": run}
        return es.Event(
            "pr_run_queued_long", f"hang:{run}", f"run:{run}", None, {**fields, **extra}
        )

    fork = hang(11, workflow="workflow 7", branch="?")
    own = hang(12, workflow="CI", branch="feat/ACME-3216-x", story="ACME-3216")
    ter.poller(tmp_path, root, [fork, own], monkeypatch).round()
    rows = {r["object"]: r for r in ter.rows(folder, "events.jsonl")}
    assert rows["run:12"]["to"] == [{"session": "sock-master-1", "as": "epic_master"}]
    assert [(d["role"], d.get("epic")) for d in ter.rows(folder, "delta.jsonl")] == [
        ("machinery", None)
    ]
    assert event_routes.targets({"routes": routes}, "pr_run_queued_long", fork.fields) == [
        "machinery"
    ]
    assert event_routes.mode({"routes": routes}, "pr_run_queued_long", fork.fields) == "line"
    assert event_routes.mode({"routes": routes}, "pr_run_queued_long", own.fields) == "digest"


def test_owners_report(tmp_path):
    """Every red event of the window has an owner: a delivery, a delta row, else `owner none`."""
    folder = tmp_path / "events"
    folder.mkdir()
    at = es.iso(NOW - 3600)
    ep.append_rows(
        folder / "events.jsonl",
        [
            {"seq": 1, "id": "a", "kind": "main_red", "object": "run:1", "source_at": at},
            {"seq": 2, "id": "b", "kind": "rc_verdict_red", "object": "run:2", "source_at": at},
            {"seq": 3, "id": "c", "kind": "main_red", "object": "run:3", "source_at": at},
            {"seq": 4, "id": "d", "kind": "pr_green", "object": "pr:x#1", "source_at": at},
            {
                "seq": 5,
                "id": "e",
                "kind": "main_red",
                "object": "run:5",
                "source_at": es.iso(NOW - 30 * 3600),
            },
        ],
    )
    ep.append_rows(
        folder / "ledger.jsonl",
        [
            {
                "id": "a",
                "to": "sock-master-1",
                "delivered": True,
                "delivered_at": es.iso(NOW - 3300),
            },
        ],
    )
    ep.append_rows(
        folder / "delta.jsonl",
        [
            {"id": "b", "role": "epic_master", "epic": "ACME-3215", "reason": "no running master"},
        ],
    )
    assert ep.owners_report(folder, NOW, ep.parse_since("24h")) == [
        f"{at} main_red run:1 · owner sock-master-1 delivered {es.iso(NOW - 3300)} (5 min)",
        f"{at} rc_verdict_red run:2 · delta: coordinator · ACME-3215",
        f"{at} main_red run:3 · owner none",
    ]


# --- the owner's commands: orders ------------------------------------------------------------

ENTRY = "0f3c9a1e-1111-4222-8333-000000000001"
OTHER = "0f3c9a1e-1111-4222-8333-000000000002"
SIDS = {n: f"sid-{n}-0000" for n in ("samu", "kiska", "smoke", "foreign")}


def own_time(monkeypatch, **replaced) -> None:
    """The poller's own ``time``: the module is shared, and ``subprocess`` sleeps by it too."""
    kept = {"time": time.time, "monotonic": time.monotonic, "sleep": time.sleep}
    monkeypatch.setattr(ep, "time", types.SimpleNamespace(**{**kept, **replaced}))


class Channel:
    """A crew with a circle, its poller and tails that beat; ``now`` is the machine's clock."""

    def __init__(self, tmp: Path, monkeypatch, circle: bool = True, events=()):
        self.tmp, self.monkeypatch, self.now = tmp, monkeypatch, ter.NOW
        self.root = ter.project(tmp)
        self.folder = tmp / "state" / "events" / "crew"
        (self.folder / "orders").mkdir(parents=True)
        (tmp / "state" / "crew").mkdir()
        if circle:
            (tmp / "state" / "crew" / "7.json").write_text("{}")
        self.start(events)

    def start(self, events=()) -> ep.Poller:
        """A poller as a fresh process has it: nothing in memory."""
        self.p = ter.poller(
            self.tmp, self.root, list(events), self.monkeypatch, clock=lambda: self.now
        )
        self.p.dir = self.folder
        (self.folder / "presence").mkdir(exist_ok=True)
        return self.p

    def beat(self, *names: str, parked: bool = False) -> None:
        for n in names:
            doc = {"name": f"{n}.sock", "member": None, "session_id": SIDS[n], "roles": []}
            path = self.folder / "presence" / f"{n}.sock.json"
            path.write_text(json.dumps({**doc, "parked": parked, "heartbeat": self.now}))

    def order(self, *names: str, entry: str = ENTRY, step: int = 0, **fields) -> Path:
        sessions = [
            {
                "session_id": SIDS[n],
                "earliest": es.iso(self.now + i * step),
                "latest": es.iso(self.now + i * step + 300),
            }
            for i, n in enumerate(names)
        ]
        path = self.folder / "orders" / f"{entry}.json"
        path.write_text(json.dumps({"command": "state", **fields, "sessions": sessions}))
        os.utime(path, (self.now, self.now))
        return path

    def out(self) -> list[tuple]:
        rows = ep.read_rows(self.folder / "events.jsonl")
        return [
            (r["fields"]["session_id"], [a["session"] for a in r["to"]])
            for r in rows
            if r["kind"] == es.COMMAND
        ]

    def orders(self) -> list[str]:
        return sorted(p.name for p in (self.folder / "orders").iterdir())


@pytest.mark.parametrize("dies_at", ["never", "after the row", "after the numbers"])
def test_a_command_goes_out_once_also_over_a_restart(tmp_path, monkeypatch, dies_at):
    ch = Channel(tmp_path, monkeypatch)
    ch.beat("samu", "kiska")
    ch.order("samu", "kiska")
    if dies_at != "never":
        real = ep.append_rows

        def dies(path, rows):
            if dies_at == "after the row":
                real(path, rows)
            raise KeyboardInterrupt  # no `except Exception` on the way catches it

        with monkeypatch.context() as m:
            m.setattr(ep, "append_rows", dies)
            with pytest.raises(KeyboardInterrupt):
                ch.p.orders()
    for _ in range(3):
        ch.start().orders()
    assert ch.out() == [(SIDS["samu"], ["samu.sock"]), (SIDS["kiska"], ["kiska.sock"])]
    assert ch.orders() == [f"{ENTRY}.taken.json"]
    ch.order("samu", "kiska")  # the entry arrives again
    ch.start().orders()
    assert len(ch.out()) == 2
    ch.now += 301
    ch.p.orders()
    assert ch.orders() == [f"{ENTRY}.over.json"]


def test_a_command_reaches_the_ordered_sessions_only(tmp_path, monkeypatch):
    """Two circles share the crew's one folder: the other circle's session hears nothing. Another
    crew's folder is not looked at."""
    ch = Channel(tmp_path, monkeypatch)
    (tmp_path / "state" / "crew" / "8.json").write_text("{}")
    ch.beat("samu", "foreign")
    other = tmp_path / "state" / "events" / "another-crew" / "orders"
    other.mkdir(parents=True)
    shutil.copy(ch.order("foreign", entry=OTHER), other / f"{OTHER}.json")
    (ch.folder / "orders" / f"{OTHER}.json").unlink()
    ch.order("samu")
    ch.p.orders()
    assert ch.out() == [(SIDS["samu"], ["samu.sock"])]
    assert [p.name for p in other.iterdir()] == [f"{OTHER}.json"]


def test_a_command_runs_never_late(tmp_path, monkeypatch):
    """A session without a tail or parked gets no row; one that comes back in time gets it, after
    the latest time none does. A clock set back ends the order instead of running it later."""
    ch = Channel(tmp_path, monkeypatch)
    ch.beat("samu")
    ch.beat("kiska", parked=True)
    ch.order("samu", "kiska", "smoke")
    ch.p.orders()
    assert ch.out() == [(SIDS["samu"], ["samu.sock"])]
    assert ch.orders() == [f"{ENTRY}.taken.json"]
    ch.now += 300
    ch.beat("smoke")
    ch.p.orders()
    assert ch.out()[1:] == [(SIDS["smoke"], ["smoke.sock"])]
    ch.now += 1
    ch.beat("kiska")
    ch.p.orders()
    assert len(ch.out()) == 2 and ch.orders() == [f"{ENTRY}.over.json"]
    ch.order("kiska", entry=OTHER)
    ch.now -= 600
    ch.beat("kiska")
    ch.p.orders()
    ch.now += 600
    ch.beat("kiska")
    ch.p.orders()
    assert len(ch.out()) == 2


def test_a_staggered_order_waits_and_can_be_withdrawn(tmp_path, monkeypatch):
    ch = Channel(tmp_path, monkeypatch)
    ch.beat("samu", "kiska", "smoke")
    ch.order("samu", "kiska", "smoke", step=30)
    ch.p.orders()
    assert [sid for sid, _ in ch.out()] == [SIDS["samu"]]
    ch.now += 30
    ch.start().orders()
    assert [sid for sid, _ in ch.out()] == [SIDS["samu"], SIDS["kiska"]]
    (ch.folder / "orders" / f"{ENTRY}.taken.json").unlink()
    ch.now += 30
    ch.p.orders()
    assert len(ch.out()) == 2 and ch.orders() == []


def test_an_order_stands_beside_the_present_events(tmp_path, monkeypatch):
    """While the sources run a slow round the orders go out between their calls; the round's own
    row keeps a number of its own, and pending, delta and news never name the command."""
    ch = Channel(tmp_path, monkeypatch)
    ch.beat("samu")
    (ch.folder / "state.json").write_text(json.dumps({"seq": 5}))
    ch.start([ter.release_pr(1)])
    found = ep.Round.run_all

    def slow(rnd):
        ch.order("samu")
        rnd.run(["gh"])
        assert ch.out() == []  # looked at a moment ago
        ch.p.orders_at -= ep.ORDERS_S
        rnd.run(["gh"])
        assert len(ch.out()) == 1
        return found(rnd)

    monkeypatch.setattr(ep.Round, "run_all", slow)
    ch.p.orders()
    ch.p.round()
    monkeypatch.setattr(ep.Round, "run_all", found)
    ch.now += 1000
    ch.p.round()
    rows = ep.read_rows(ch.folder / "events.jsonl")
    assert [(r["seq"], r["kind"]) for r in rows] == [(6, es.COMMAND), (7, "release_pr_blocked")]
    state = json.loads((ch.folder / "state.json").read_text())
    assert state["seq"] == 7 and state["pending"] == {} and not state.get("news")
    assert {d["kind"] for d in ep.read_rows(ch.folder / "delta.jsonl")} == {"release_pr_blocked"}


def test_an_order_between_two_news_items_keeps_the_numbers_apart(tmp_path, monkeypatch):
    ch = Channel(tmp_path, monkeypatch)
    ch.beat("samu")
    ch.start([ter.prod_pr(1)])  # damage without a receiver: a news item
    real = ep.append_rows

    def then_order(path, rows):
        real(path, rows)
        if rows and rows[0].get("kind") == "prod_gate_blocked" and path.name == "events.jsonl":
            ch.order("samu")

    monkeypatch.setattr(ep, "ORDERS_S", 0)
    monkeypatch.setattr(ep, "append_rows", then_order)
    ch.p.round()
    rows = ep.read_rows(ch.folder / "events.jsonl")
    assert [(r["seq"], r["kind"]) for r in rows] == [(1, "prod_gate_blocked"), (2, es.COMMAND)]
    assert json.loads((ch.folder / "state.json").read_text())["seq"] == 2


def test_a_bad_order_stops_no_other_and_no_circle_means_no_orders(tmp_path, monkeypatch):
    ch = Channel(tmp_path, monkeypatch)
    ch.beat("samu")
    for i, text in enumerate(
        ["{", "[]", '{"command": "state"}', '{"command": "rm", "sessions": []}']
    ):
        name = f"0f3c9a1e-0000-4222-8333-00000000000{i}"
        (ch.folder / "orders" / f"{name}.json").write_text(text)
    ch.order("samu")
    ch.p.orders()
    assert len(ch.out()) == 1
    assert [n for n in ch.orders() if ".over." not in n] == [f"{ENTRY}.taken.json"]
    alone = Channel(tmp_path / "alone", monkeypatch, circle=False)
    alone.beat("samu")
    alone.order("samu")
    alone.p.orders()
    assert alone.out() == [] and alone.orders() == [f"{ENTRY}.json"]


def test_the_window_a_session_runs_in_now_gets_the_command(tmp_path, monkeypatch):
    """After `/clear` the tail serves the new id and the old one reaches nobody. A dead window's
    tail that still beats beside the resumed one gets nothing."""
    ch = Channel(tmp_path, monkeypatch)
    ch.beat("samu", "kiska")
    path = ch.folder / "presence" / "samu.sock.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "current_session": SIDS["smoke"]}))
    dead = json.loads((ch.folder / "presence" / "kiska.sock.json").read_text())
    (ch.folder / "presence" / "0.sock.json").write_text(json.dumps({**dead, "name": "0.sock"}))
    (ch.folder / "tails").mkdir()
    (ch.folder / "tails" / "0.sock.json").write_text(json.dumps({"started": 1}))
    (ch.folder / "tails" / "kiska.sock.json").write_text(json.dumps({"started": 2}))
    ch.order("samu", "smoke", "kiska")
    ch.p.orders()
    assert ch.out() == [(SIDS["smoke"], ["samu.sock"]), (SIDS["kiska"], ["kiska.sock"])]


@pytest.mark.parametrize("reason, again", [("gone", True), ("not delivered", False)])
def test_a_session_resumed_after_a_crash_still_gets_the_command(
    tmp_path, monkeypatch, reason, again
):
    """Only where surely nothing went out a second row is written, for the session's next tail."""
    ch = Channel(tmp_path, monkeypatch)
    ch.beat("samu")
    ch.order("samu")
    ch.p.orders()
    (sent,) = ep.read_rows(ch.folder / "events.jsonl")
    ep.append_rows(
        ch.folder / "ledger.jsonl", [{"id": sent["id"], "to": "samu.sock", "reason": reason}]
    )
    old = ch.folder / "presence" / "samu.sock.json"
    doc = {**json.loads(old.read_text()), "name": "9.sock"}
    old.unlink()
    (ch.folder / "presence" / "9.sock.json").write_text(json.dumps(doc))
    for _ in range(2):
        ch.start().orders()
    more = [(SIDS["samu"], ["9.sock"])] if again else []
    assert ch.out() == [(SIDS["samu"], ["samu.sock"]), *more]


@pytest.mark.parametrize("circle, naps", [(True, [30, 30]), (False, [300])])
def test_the_loop_looks_at_orders_between_the_rounds(tmp_path, monkeypatch, circle, naps):
    """A round that failed sleeps five minutes: the orders do not wait for it. A crew without a
    circle sleeps as it always did."""
    monkeypatch.setenv("HOME", str(tmp_path))  # else the plugin installed here would take over
    monkeypatch.setenv("WE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    root = ter.project(tmp_path)
    if circle:
        (tmp_path / "state" / "crew").mkdir(parents=True)
        (tmp_path / "state" / "crew" / "7.json").write_text("{}")
    slept, looks = [], []

    def nap(seconds):
        slept.append(round(seconds))
        if len(slept) == len(naps):
            (root / ".weside" / "config.json").unlink()

    def fails(_self):
        raise OSError

    with monkeypatch.context() as m:
        own_time(m, sleep=nap)
        m.setattr(ep.Poller, "round", fails)
        m.setattr(ep.Poller, "orders", lambda _self: looks.append(1))
        assert ep.run_loop(root) == 0
    assert slept == naps and len(looks) == len(naps)


def test_the_poller_ends_when_its_folder_is_no_longer_the_crews(tmp_path, monkeypatch):
    """The repo got its address: the next session starts one in the new folder, two would poll."""
    for name, value in env_for(tmp_path).items():
        monkeypatch.setenv(name, value)
    root = ter.project(tmp_path)
    folder = ep.events_dir(root)

    def pushed(_self):
        url = "https://github.com/acme/app.git"
        subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(root), "remote", "add", "origin", url], check=True)
        return ep.read_block(root / ".weside" / "config.json")

    own_time(monkeypatch, sleep=lambda _s: None)
    monkeypatch.setattr(ep.Poller, "round", pushed)
    begun = []
    starts = lambda *a: begun.append(a[2]) or types.SimpleNamespace(pid=1)  # noqa: E731
    monkeypatch.setattr(ep, "start_poller", starts)
    assert ep.run_loop(root, rounds=9) == 0
    assert ep.events_dir(root) != folder
    assert (folder / "poller.log").read_text().count("another one now") == 1
    assert not ep.lock_held(folder) and begun == [ep.events_dir(root)]


# --- a newer version of the plugin -----------------------------------------------------------


def install(tmp: Path, version: str, script: str | None, claims: str = "") -> Path:
    """An installed plugin below ``tmp``'s home; ``script`` is its poller, None: it has none yet."""
    place = tmp / "cache" / version
    (place / ".claude-plugin").mkdir(parents=True)
    (place / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": version}))
    center = place / "scripts" / "command_center"
    center.mkdir(parents=True)
    if script is not None:
        (center / "event_poller.py").write_text(script)
    listed = tmp / ".claude" / "plugins" / "installed_plugins.json"
    listed.parent.mkdir(parents=True)
    entry = {"scope": "user", "version": claims or version, "installPath": str(place)}
    listed.write_text(json.dumps({"plugins": {"we@acme": [entry]}}))
    return place


@pytest.mark.parametrize(
    "version, claims, script, starts",
    [
        ("999.0.0", "", "raise SystemExit(1)", 1),  # its files are not all there
        ("999.0.0", "", None, 0),
        ("0.0.1", "", "pass", 0),
        ("own", "", "pass", 0),
        ("own", "999.0.0", "pass", 0),  # the list runs ahead of the files
    ],
)
def test_the_poller_goes_on_without_a_newer_one_that_runs(
    tmp_path, monkeypatch, version, claims, script, starts
):
    own = plugin_install.root_version(plugin_install.OWN_ROOT)
    install(tmp_path, own if version == "own" else version, script, claims)
    for name, value in env_for(tmp_path).items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    root = ter.project(tmp_path)
    begun, real = [], ep.start_poller
    monkeypatch.setattr(ep, "start_poller", lambda *a: begun.append(1) or real(*a))
    clock = iter(range(0, 10**6, 100))
    own_time(monkeypatch, sleep=lambda _s: None, monotonic=lambda: next(clock))
    assert ep.run_loop(root, rounds=3) == 0
    beat = json.loads((ep.events_dir(root) / "heartbeat.json").read_text())
    assert (beat["pid"], len(begun)) == (os.getpid(), starts)


def test_an_older_poller_hands_over_to_the_installed_one(tmp_path):
    """Two older pollers start at once: one newer poller is left, it goes on from the written state
    and starts no further one."""
    root, env = ter.project(tmp_path), env_for(tmp_path)
    del env["CLAUDE_CONFIG_DIR"]
    place = install(tmp_path, "999.0.0", None)
    shutil.copytree(HERE.parent, place / "scripts", dirs_exist_ok=True)
    shutil.copytree(HERE.parents[1] / "hooks", place / "hooks")
    folder = ep.events_dir(root, env)
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(json.dumps({"seq": 41}))
    script = place / "scripts" / "command_center" / "event_poller.py"

    def running() -> list[int]:
        out = subprocess.run(
            ["pgrep", "-f", f"event_poller.py run --root {root}"],
            capture_output=True,
            text=True,
            check=False,
        )
        return [int(pid) for pid in out.stdout.split()]

    old = [
        subprocess.Popen([sys.executable, str(SCRIPT), "run", "--root", str(root)], env=env)
        for _ in range(2)
    ]
    try:
        assert [p.wait(timeout=30) for p in old] == [0, 0]
        assert wait_for((folder / "heartbeat.json").exists)
        assert wait_for(lambda: len(running()) == 1)
        (pid,) = running()
        assert str(script) in Path(f"/proc/{pid}/cmdline").read_text()
        assert json.loads((folder / "heartbeat.json").read_text())["pid"] == pid
        assert json.loads((folder / "state.json").read_text())["seq"] == 41
        log = (folder / "poller.log").read_text()
        assert log.count(" start pid=") <= 3  # both old ones and the newer one, no further
    finally:
        for pid in running():
            os.kill(pid, signal.SIGTERM)


@pytest.mark.parametrize("order", ["same round", "verdict first", "marker first"])
def test_one_message_per_run_and_receiver(tmp_path, monkeypatch, order):
    """``rc_verdict_red`` and the marker's ``main_red`` name the same run: a receiver of both
    hears once, the epic's master keeps its ``main_red``."""
    routes = {**MASTER_ROUTES, "rc_verdict_red": {"to": ["machinery"]}}
    root = ter.project(tmp_path, routes)
    folder = tmp_path / "events"
    crew_board(tmp_path, monkeypatch)
    master_presence(folder, "sock-master-1", "sid-master-1")
    machinery = ter.CREW["roles"]["machinery"]
    master_presence(folder, "sock-machine", "sid-machine")
    path = folder / "presence" / "sock-machine.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "member": machinery}))
    verdict = es.Event(
        "rc_verdict_red",
        "rc:acme/app:9001",
        "run:9001",
        es.iso(NOW),
        {"repo": "acme/app", "tag": "v1.2.3-rc.1", "verdict": "red", "run_id": 9001},
    )
    rounds = {
        "same round": [[verdict, marker_red()]],
        "verdict first": [[verdict], [marker_red()]],
        "marker first": [[marker_red()], [verdict]],
    }[order]
    for found in rounds:
        ter.poller(tmp_path, root, found, monkeypatch).round()
    rows = ter.rows(folder, "events.jsonl")
    heard = [(a["session"], r["kind"]) for r in rows for a in r["to"]]
    assert [s for s, _ in heard].count("sock-machine") == 1
    assert ("sock-master-1", "main_red") in heard
