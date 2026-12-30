#!/usr/bin/env python3
"""The owner's commands from weside, run on this machine: at most once, never late, and only for the
sessions of the entry's own circle.

`crew_answers.py` `Applier` hands an entry of kind `command` here every two seconds until it has a
result (docs/board.md § The crew in weside: the entry, the files, the results). weside sends a name
and at most one choice; what they mean stands in `TABLE` here, the words the sessions read in
`event_routes.py`, an update's command lines in the crew file. No text, path, version or source
comes from outside.

- **One start at most.** `<circle>.runs/<entry id>.json` is the start mark: linked into place whole and
  on disk before anything goes out, never made twice. An entry whose run is there starts nothing
  again, also when the run cannot be read. A stop at any point leaves one of these:
  before the mark, nothing happened and the entry is checked anew; after it and before the order
  (or the update's process), nobody can tell and the run ends as `unknown`; later, the run is
  watched on from its file. The end of a retro is marked before it goes out, too, so it is lost
  rather than told twice; the findings then wait for the next `/we:optimize`.
- **Never late.** The seconds left are weside's (`expires_in_s`), counted from the entry file's own
  time, which the carrier writes once. Anything but 0 to 600, or a file from the future, ends as
  `expired`. A line goes out within `ep.ORDER_LATE_S` of its time and within the run's.
- **Whom.** The companions and masters of the circle's own document, matched by session id with the
  tails of the crew's event channel (`event_poller.py` § Orders); a worker's master answers for it.
- **When a run ends.** Once each session has its last word (it was not reached; or it arrived and,
  where the command asks for one, answered), or its time is over. Late replies count for
  `AFTER_S` more, so the last one is not lost behind the result.
- **A board that moved** (the carrier took the entry away, says `other_machine`, or this machine has
  another id): what still waits is withdrawn. An update that runs is not stopped.
- **The update** runs the crew's `commands.update` as the merged state has it (`merged_update`),
  never the working tree's, in a process with a session of its own: the collector's launcher ends
  the collector with its whole group, also because of this very update. That process and its tools hold a
  lock as long as they live, so "died" is told from "runs". It has `UPDATE_ENV` and no other variable. At the
  end of the run's time the tool's whole process group is killed.

Two runs: the collector's lock, one per machine · Human: the command's page names who was not
reached, who is silent, and `unknown`.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import crew as crew_mod  # noqa: E402
import crew_circle  # noqa: E402
import event_poller as ep  # noqa: E402
import flow_intervals as fi  # noqa: E402
import risk_runner  # noqa: E402
from event_routes import RETRO_QUESTIONS  # noqa: E402
from event_sources import COMMAND, event_id, iso  # noqa: E402

KIND = "command"


class Command(NamedTuple):
    options: tuple
    answered_by: str | None  # `line`, `reply`, `versions`; None: that it arrived is enough
    lasts_s: int  # with the ten minutes an entry lives never past weside's lock of an hour


UPDATE = "update"
TABLE = {
    "state": Command((), "line", 600),
    "resume": Command((), None, 600),
    "maintenance": Command(("10", "30", "60"), None, 600),
    "prepare_restart": Command((), "reply", 1800),
    "retro": Command(tuple(RETRO_QUESTIONS), "reply", 3000),
    UPDATE: Command((), "versions", 600),
}
FIELDS = {
    *("document_id", "moved_at", "entry_id", "kind", "target", "text", "author"),
    *("created_at", "expires_at", "expires_in_s", "command", "option", "client_command_id"),
}
LEFT_MAX_S = 600
AT_ONCE, EVERY_S = 3, 30  # `resume`: so many sessions wake at a time
SETTLE_S = 30  # a tail writes its ledger row after the latest time by at most a cycle
AFTER_S = 3600
KEEP_S = 30 * 86400
SESSIONS_MAX, REPLY_MAX, REACH_MAX = 200, 100_000, 100
VERSION = re.compile(r"[A-Za-z0-9.+-]{1,32}")
VERSION_S = 10
UPDATE_ENV = ("HOME", "PATH", "LANG")
RUN = re.compile(r"([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\.json")


class NotStartedError(Exception):
    """An entry whose command does not start, with its result; the message names no content."""

    def __init__(self, why: str, result: str = "refused", detail: str | None = "unreadable"):
        super().__init__(why)
        self.result, self.detail = result, detail


class ReplyError(Exception):
    """A reply that is not taken; the message is for the session."""


def _whole(value, most: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= most


# --- the entry -----------------------------------------------------------------------------------


def read_entry(entry: dict, entry_id: str) -> tuple[str, str | None]:
    """(the command, its choice), or `NotStartedError`."""
    unknown = sorted(set(entry) - FIELDS)
    if unknown:
        raise NotStartedError(f"field {unknown[0][:40]!a} is not known")
    name, option = entry.get("command"), entry.get("option")
    row = TABLE.get(name) if isinstance(name, str) else None
    if row is None:
        raise NotStartedError("field 'command' is not in the table")
    try:
        client = str(uuid.UUID(entry.get("client_command_id")))
    except (ValueError, TypeError, AttributeError):
        client = None
    fits = {
        "entry_id": entry.get("entry_id") == entry_id,
        "target": entry.get("target") is None,
        "text": entry.get("text") is None,
        "option": option in (row.options or (None,)),
        "client_command_id": client is not None,
        "created_at": fi.parse_ts(entry.get("created_at")) is not None,
    }
    wrong = [field for field, ok in fits.items() if not ok]
    if wrong:
        raise NotStartedError(f"field {wrong[0]!r} has no value of the contract")
    return name, option


def time_left(entry: dict, written: float, now: float) -> tuple[float, float] | None:
    """(the seconds left, the moment of the tap on this machine's clock) of a checked entry whose
    file was written at `written`; None once it lapsed or where nobody can tell."""
    said, age = entry.get("expires_in_s"), now - written
    created, expires = fi.parse_ts(entry["created_at"]), fi.parse_ts(entry.get("expires_at"))
    if not _whole(said, LEFT_MAX_S) or age < 0 or said <= age or expires is None:
        return None
    # both by weside's clock, so this machine's plays no part; the frame's seconds are cut whole
    before = (expires - created).total_seconds() - said
    if not 0 <= before <= LEFT_MAX_S:
        return None
    return said - age, written - before


# --- the crew on this machine --------------------------------------------------------------------


class Place(NamedTuple):
    crew_file: Path
    crew: dict
    events: Path | None  # the event channel's folder; None: the crew has none


def place_of(crew_file: Path, crew: dict) -> Place:
    root = ep.project_root(crew_file.parent.parent)
    on = root is not None and ep.read_block(root / ".weside" / "config.json") is not None
    return Place(crew_file, crew, ep.events_dir(root) if on else None)


def _json(path: Path) -> Any:
    """The file's content; None when there is none or it cannot be read."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


def choose(name: str, items: list, place: Place, now: float) -> list[dict]:
    """The sessions of a circle's document that the command is for, in the order they get it, each
    with `missed` when it cannot be reached. `resume` is for those that stand: one at work is not in it."""
    rows = {i["key"]: i["facts"] for i in items if i["kind"] == "session"}
    live = ep.presences(place.events, now) if place.events else []
    coordinator = (place.crew.get("roles") or {}).get("coordinator")
    out = []
    for sid, facts in rows.items():
        tails = [p for p in live if ep.session_of(p) == sid]
        heads = facts["role"] in ("companion", "master") or facts["is_companion"]
        if facts["role"] == "worker" or not (tails or heads):
            continue
        if name == "resume" and facts["state"] == "busy":
            continue
        parked = facts["activity"] == "parked" or any(p.get("parked") for p in tails)
        missed = "parked" if parked else None if tails else "no_channel"
        mine = [f for f in rows.values() if f["role"] == "worker" and f["started_by"] == sid]
        first = 0 if coordinator and facts["member"] == coordinator else 1
        rank = first if first == 0 or facts["role"] == "master" else 2
        out.append(
            (rank, {"id": sid, "name": facts["name"], "workers": len(mine), "missed": missed})
        )
    return [s for _, s in sorted(out, key=lambda pair: pair[0])][:SESSIONS_MAX]


def offer(place: Place, items: list, home: bool) -> list[dict]:
    """What the machine offers a circle now (the contract's `commands`), from its document's items.
    The update belongs to the crew's own circle alone (`home`), as the load target does."""
    names = [n for n in TABLE if n != UPDATE] if place.events else []
    if home and merged_update(place.crew_file, fetch=False):
        names.append(UPDATE)
    now = time.time()
    out = []
    for name in names:
        found = [] if name == UPDATE else choose(name, items, place, now)
        out.append(
            {
                "name": name,
                "options": list(TABLE[name].options),
                "reaches": sum(1 for s in found if not s["missed"]),
                "answered_by": TABLE[name].answered_by,
            }
        )
    return out


def merged_update(crew_file: Path, fetch: bool = True) -> list | None:
    """`commands.update` as the merged state has it (`risk.rules_from` of the crew file, which is
    itself read there); None when it cannot be read. The checkout's own file is never asked."""
    root, git = str(crew_file.parent.parent), risk_runner.plain_git
    ref = read = risk_runner.RULES_FROM
    crew: dict = {}
    try:
        for _ in range(2):
            if fetch and not risk_runner.fetch_rules(root, ref, git):
                return None
            found = crew_mod.find_at_rev(ref, root)
            if found is None or found[0].startswith("..") or os.path.isabs(found[0]):
                return None  # a file outside the repo is as somebody left it, not as merged
            crew = crew_mod.load_text(f"{ref}:{found[0]}", found[1])
            read, ref = ref, crew["risk"]["rules_from"]
            if ref == read:
                break
    except crew_mod.CrewError:
        return None
    return crew["commands"]["update"]


# --- files ---------------------------------------------------------------------------------------


def _sync(folder: Path) -> None:
    fd = os.open(str(folder), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _temp(target: Path, doc: dict) -> str:
    """`doc` on disk beside `target`, mode 600, under a name nobody looks at."""
    fd, tmp = tempfile.mkstemp(prefix=".new-", suffix=".tmp", dir=str(target.parent))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
        fh.flush()
        os.fsync(fh.fileno())
    return tmp


def _save(target: Path, doc: dict) -> None:
    tmp = _temp(target, doc)
    try:
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    _sync(target.parent)


def _mark(target: Path, run: dict) -> None:
    """The start mark: whole, on disk, and an error when it is there already."""
    if not target.parent.is_dir():
        target.parent.mkdir(mode=0o700, parents=True)
        _sync(target.parent.parent)
    tmp = _temp(target, run)
    try:
        os.link(tmp, target)
    finally:
        os.unlink(tmp)
    _sync(target.parent)


def _lay_order(events: Path, obj: str, fields: dict, sessions: list[tuple]) -> None:
    """One order for the poller (`event_poller.py` § Orders): (session id, earliest, latest) each."""
    folder = events / "orders"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    rows = [{"session_id": s, "earliest": iso(a), "latest": iso(b)} for s, a, b in sessions]
    _save(folder / f"{obj}.json", {**fields, "sessions": rows})


def _ordered(events: Path, obj: str) -> bool:
    """Whether the order is there, in the order the poller renames it: a look never misses one."""
    return any(
        (events / "orders" / f"{obj}{end}.json").exists() for end in ("", ".taken", ".over")
    )


def _withdraw(events: Path, entry_id: str) -> None:
    for obj in (entry_id, f"{entry_id}-end"):
        for end in ("", ".taken"):
            (events / "orders" / f"{obj}{end}.json").unlink(missing_ok=True)


def reach(folder: Path, circle: int, now: float) -> dict[str, dict]:
    """The contract's `command_reach`: how far each run of the circle got, while it is open and for
    `AFTER_S` after."""
    out = []
    for path in (folder / f"{circle}.runs").glob("*.json"):
        found = RUN.fullmatch(path.name)
        try:
            if not found or now - path.stat().st_mtime > 2 * AFTER_S:
                continue
        except OSError:
            continue
        run = _json(path)
        if not _is_run(run) or (run["result"] and now - run["ended_at"] > AFTER_S):
            continue
        out.append((run["started_at"], found.group(1), run))
    fields = ("id", "name", "workers", "arrived_at", "missed", "reply")
    return {
        eid: {
            "sessions": [{f: s.get(f) for f in fields} for s in run["sessions"]],
            "versions": run["versions"],
        }
        for _, eid, run in sorted(out, key=lambda x: x[:2])[-REACH_MAX:]
    }


def marks(folder: Path) -> list[Path]:
    """The files whose change makes the collector write its documents at once."""
    return [p for p in sorted(folder.glob("*.runs/*.json")) if RUN.fullmatch(p.name)]


def _run(path: Path) -> dict | None:
    """The run in `path`, None when what it holds is none. A file that cannot be opened right now is
    an error: it says nothing of the run."""
    try:
        run = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError):
        return None
    return run if _is_run(run) else None


def _is_run(run) -> bool:
    return isinstance(run, dict) and run.get("command") in TABLE and "result" in run


# --- a session's reply -----------------------------------------------------------------------------


def _replies(path: Path) -> Path:
    return path.with_suffix(".replies")


def reply(folder: Path, entry_id: str, session_id: str | None, word: str, now: float) -> None:
    """`board.py command-reply`: one line in the run's reply file, or `ReplyError`."""
    found = RUN.fullmatch(f"{entry_id}.json")
    paths = list(folder.glob(f"*.runs/{entry_id}.json")) if found else []
    run = _json(paths[0]) if paths else None
    if not _is_run(run):
        raise ReplyError(f"no command {entry_id} runs here")
    if TABLE[run["command"]].answered_by != "reply":
        raise ReplyError(f"the command {run['command']} takes no reply")
    if session_id not in {s["id"] for s in run["sessions"]}:
        raise ReplyError("this session was not asked")
    if run["command"] == "retro":
        value: Any = (
            0 if word == "nothing" else int(word) if re.fullmatch(r"\d{1,6}", word) else None
        )
        if value is None or value > REPLY_MAX:
            raise ReplyError("a retro takes the number of findings, or `nothing`")
    elif word != "ready":
        raise ReplyError(f"the command {run['command']} takes `ready`")
    else:
        value = word
    row = json.dumps({"session_id": session_id, "reply": value, "at": iso(now)}) + "\n"
    fd = os.open(str(_replies(paths[0])), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, row.encode())  # one write, so two sessions at once leave two lines
    finally:
        os.close(fd)


# --- the runs ------------------------------------------------------------------------------------


class Commands:
    """The commands of every circle in `folder`, for the crew of `cwd`. What it keeps in memory only
    saves reading: a new one goes on from the files."""

    def __init__(self, folder: Path, cwd: Path, log, clock=time.time):
        self.folder, self.cwd, self.log, self.clock = folder, cwd, log, clock
        self.over: dict = {}  # run file → its time, of runs nothing can change any more
        self.rows: tuple = (None, {})  # the ledger's state, its rows by event
        self.docs: dict = {}  # a circle's document → its state, its content

    def place(self) -> Place:
        path = crew_mod.find(crew_circle.checkout_of(self.cwd))
        if path is None:
            raise crew_mod.CrewError("no crew file")
        return place_of(path, crew_mod.load(path))

    def run_file(self, file: Path) -> Path:
        return file.parent.with_name(f"{file.parent.name.split('.')[0]}.runs") / file.name

    def moved(self, circle: str) -> bool:
        head = _json(self.folder / f"{circle}.weside.json")
        reason = head.get("reason") if isinstance(head, dict) else None
        return isinstance(reason, dict) and reason.get("code") == "other_machine"

    def document(self, circle: str) -> dict:
        """The circle's document, read again only when it changed; an error while there is none,
        which says nothing of an entry."""
        path = self.folder / f"{circle}.json"
        state = path.stat().st_mtime_ns
        if self.docs.get(path, (None,))[0] != state:
            self.docs[path] = (state, json.loads(path.read_text(encoding="utf-8")))
        return self.docs[path][1]

    # the entry

    def take(self, file: Path, entry: dict) -> tuple | None:
        """Start the entry's command unless it was started; its result `(result, detail, at)` once
        there is one."""
        path, circle = self.run_file(file), file.parent.name.split(".")[0]
        if path.exists():
            run = _run(path)
            if run is None:
                self.log(f"entry {file.stem}: its run cannot be read, so it counts as started")
                return "unknown", None, None
            return (run["result"], None, iso(run["ended_at"])) if run["result"] else None
        if self.moved(circle):
            return None
        try:
            run = self.check(file, entry)
        except NotStartedError as exc:
            self.log(f"entry {file.stem}: {exc.result}, {exc}")
            return exc.result, exc.detail, None
        self.start(path, file.stem, run)
        return None

    def check(self, file: Path, entry: dict) -> dict:
        """The run an entry asks for, nothing of it started, or `NotStartedError`."""
        name, option = read_entry(entry, file.stem)
        self.until(file, entry, option)
        doc, place = self.document(file.parent.name.split(".")[0]), self.place()
        offered = name in {c["name"] for c in doc["commands"]}
        tools = merged_update(place.crew_file) if offered and name == UPDATE else []
        if tools is None:
            raise NotStartedError(
                "the merged `commands.update` cannot be read", detail="update_unreadable"
            )
        if offered and name != UPDATE and not place.events:
            # a config half written says nothing: an error, so the entry is looked at again
            config = crew_mod._main_worktree_dir(place.crew_file) / "config.json"
            if json.loads(config.read_text(encoding="utf-8")).get("events") is not None:
                raise OSError("the config was just written")
        if not offered or not (tools if name == UPDATE else place.events):
            raise NotStartedError(f"{name} is not offered", detail=None)
        before = versions(tools)
        until = self.until(file, entry, option)  # git and the tools took their time
        now = self.clock()
        return {
            "command": name,
            "option": option,
            "started_at": now,
            "ends_at": now + TABLE[name].lasts_s,
            "ended_at": None,
            "result": None,
            "until": until,
            "events": str(place.events) if place.events else None,
            "sessions": [] if name == UPDATE else choose(name, doc["items"], place, now),
            "tools": tools,
            "versions": before,
            "end": None,
        }

    def until(self, file: Path, entry: dict, option: str | None) -> float | None:
        """Until when a maintenance lasts, None for any other command; `NotStartedError` when it is
        too late to start."""
        now = self.clock()
        found = time_left(entry, file.stat().st_mtime, now)
        ends = None
        if found and entry["command"] == "maintenance":
            ends = found[1] + int(option) * 60
        if found is None or (ends is not None and ends <= now):
            raise NotStartedError("too late", "expired", None)
        return ends

    def start(self, path: Path, entry_id: str, run: dict) -> None:
        name, now, until = run["command"], run["started_at"], run["until"]
        going = [s for s in run["sessions"] if not s["missed"]]
        last = min(run["ends_at"], until or run["ends_at"])
        times = []
        for n, s in enumerate(going):
            first = now + (n // AT_ONCE * EVERY_S if name == "resume" else 0)
            s["latest"] = min(first + ep.ORDER_LATE_S, last)
            if first < last:
                times.append((s["id"], first, s["latest"]))
        run["ordered"] = bool(times)
        _mark(path, run)
        self.log(f"entry {entry_id}: {name} started, {len(going)} sessions")
        fields = {"command": name}
        if name == "maintenance":
            fields["until"] = iso(until)
        elif name == "retro":
            fields["question"] = run["option"]
        try:
            if name == UPDATE:
                _launch(path)
            elif times:
                _lay_order(Path(run["events"]), entry_id, fields, times)
        except Exception as exc:  # it may have gone out all the same
            self.log(f"entry {entry_id}: {name} could not go out ({type(exc).__name__})")
            if run["events"]:
                _withdraw(Path(run["events"]), entry_id)
            self.end(path, run, "unknown")

    # the watch

    def watch(self, machine: str) -> None:
        """One look at every run that can still change; one that fails stops no other."""
        for path in marks(self.folder):
            try:
                at = path.stat().st_mtime_ns
                if self.over.get(path) == at:
                    if self.clock() - at / 1e9 > KEEP_S:
                        self.drop(path)
                    continue
                run = _run(path)
                if run is None or (
                    run["result"] and not 0 <= self.clock() - run["ended_at"] <= AFTER_S
                ):
                    self.over[path] = at
                elif run["result"]:
                    if run["command"] != UPDATE:
                        self.told(path, run)
                else:
                    self.look(path, run, machine)
            except Exception as exc:  # this machine's fault: looked at again
                self.log(f"run {path.stem}: {type(exc).__name__}")

    def drop(self, path: Path) -> None:
        run = _json(path)
        if _is_run(run) and run["events"]:
            for old in (Path(run["events"]) / "orders").glob(f"{path.stem}*.json"):
                old.unlink(missing_ok=True)
        for old in path.parent.glob(f"{path.stem}.*"):
            old.unlink(missing_ok=True)
        self.over.pop(path, None)

    def ours(self, path: Path, machine: str) -> bool:
        """Whether the board is still this machine's: the carrier takes the entry of one that moved
        away, and says so before it does."""
        circle = path.parent.name.split(".")[0]
        try:
            text = (self.folder / f"{circle}.entries" / path.name).read_text(encoding="utf-8")
        except FileNotFoundError:
            return False
        return json.loads(text)["document_id"] == machine and not self.moved(circle)

    def end(self, path: Path, run: dict, result: str) -> None:
        run["result"], run["ended_at"] = result, self.clock()
        _save(path, run)
        self.log(f"run {path.stem}: {run['command']} ended as {result}")

    def look(self, path: Path, run: dict, machine: str) -> None:
        now, entry_id = self.clock(), path.stem
        events = Path(run["events"]) if run["events"] else None
        # a clock set back behind the start: how long it runs cannot be told any more
        over = not run["started_at"] - ep.CLOCK_SLACK_S <= now < run["ends_at"]
        if not self.ours(path, machine):
            if events:
                _withdraw(events, entry_id)
            self.end(path, run, "unknown")
        elif run["command"] == UPDATE:
            self.updated(path, run, now)
        elif run["ordered"] and not _ordered(events, entry_id):
            self.told(path, run, save=False)
            self.end(path, run, "unknown")
        else:
            changed = self.told(path, run, over, save=False)
            by = TABLE[run["command"]].answered_by
            items = self.document(path.parent.name.split(".")[0])["items"] if by == "line" else []
            if over or all(_last_word(s, by, items) for s in run["sessions"]):
                if run["command"] == "retro":
                    self.end_retro(path, run)
                self.end(path, run, "done")
            elif changed:
                _save(path, run)

    def told(self, path: Path, run: dict, over: bool = True, save: bool = True) -> bool:
        """What the tails' ledger and the replies say of each session; whether that is news."""
        before = json.dumps(run["sessions"])
        rows, now = self.ledger(Path(run["events"])), self.clock()
        replies = {}
        for row in ep.read_rows(_replies(path)):
            replies[row.get("session_id")] = row.get("reply")
        for s in run["sessions"]:
            if s["id"] in replies:
                s["reply"], s["missed"] = replies[s["id"]], None
            if s["missed"] in ("parked", "no_channel"):
                continue
            mine = rows.get(event_id(f"{COMMAND}:{path.stem}:{s['id']}"), [])
            there = next((r for r in mine if r.get("delivered")), None)
            why = {r.get("reason") for r in mine}
            if there:
                s["arrived_at"], s["missed"] = there.get("delivered_at"), None
            elif s.get("reply") is None:
                late = over or now > s["latest"] + SETTLE_S or bool(why - {"gone"})
                # an older tail knows neither the kind nor, later, a name new in the table
                old = bool(why & {"not routed", "unreadable"})
                s["missed"] = "old_version" if old else "not_delivered" if late else None
        changed = json.dumps(run["sessions"]) != before
        if changed and save:
            _save(path, run)
        return changed

    def ledger(self, events: Path) -> dict:
        """The ledger's rows by event, read again only when it changed."""
        path = events / "ledger.jsonl"
        try:
            stat = path.stat()
        except OSError:
            return {}
        state = (str(path), stat.st_ino, stat.st_size, stat.st_mtime_ns)
        if self.rows[0] != state:
            by_id: dict = {}
            for row in ep.read_rows(path):
                by_id.setdefault(row.get("id"), []).append(row)
            self.rows = (state, by_id)
        return self.rows[1]

    def end_retro(self, path: Path, run: dict) -> None:
        """Tell the `hr` session once that the findings are there, else the coordinator to wake it."""
        if run["end"] or not any(s.get("arrived_at") for s in run["sessions"]):
            return
        place, now = self.place(), self.clock()
        roles = place.crew.get("roles") or {}
        items = self.document(path.parent.name.split(".")[0])["items"]
        members = {i["key"]: i["facts"]["member"] for i in items if i["kind"] == "session"}
        there = [s["id"] for s in choose("retro", items, place, now) if not s["missed"]]
        for role in ("hr", "coordinator"):
            sid = next((x for x in there if roles.get(role) and members[x] == roles[role]), None)
            if sid:
                break
        else:
            return
        quiet = [
            {"name": s["name"], "session_id": s["id"]}
            for s in run["sessions"]
            if s.get("reply") is None and s["missed"] != "parked"
        ]
        run["end"] = {"to": role, "at": now}
        _save(path, run)
        fields = {"command": "retro_end", "to": role, "silent": quiet}
        _lay_order(place.events, f"{path.stem}-end", fields, [(sid, now, now + ep.ORDER_LATE_S)])

    def updated(self, path: Path, run: dict, now: float) -> None:
        runs = _held(path)  # asked first: the process writes its outcome before it ends
        found = _json(path.with_suffix(".update"))
        if isinstance(found, dict):
            run["versions"] = found["versions"]
            self.end(path, run, "done")
        elif not runs or now > run["ends_at"] + 2 * VERSION_S * (len(run["tools"]) + 1):
            after = versions(run["tools"])
            for v, new in zip(run["versions"], after):
                v["after"] = new["before"]
            self.end(path, run, "unknown")


def _last_word(s: dict, by: str | None, items: list) -> bool:
    """Whether nothing more is expected of a session, by what the command asks for."""
    if by == "reply" and s.get("reply") is not None:
        return True
    if s["missed"] or by is None or not s.get("arrived_at"):
        return bool(s["missed"] or s.get("arrived_at"))
    return by == "line" and _answered(s, items)


def _answered(s: dict, items: list) -> bool:
    """Whether a session wrote its line after the command, by weside's own measure: a member's state
    text this session wrote, else its board line, which holds minutes only."""
    arrived = fi.parse_ts(s["arrived_at"])
    facts = next((i["facts"] for i in items if (i["kind"], i["key"]) == ("session", s["id"])), {})
    text = next(
        (i for i in items if i["kind"] == "member_state" and i["key"] == facts.get("member")), None
    )
    if facts.get("member") and (text is None or text["facts"].get("written_by") == s["id"]):
        written = fi.parse_ts(text["written_at"]) if text else None
        return written is not None and written >= arrived
    said = fi.parse_ts(facts.get("said_at"))
    return said is not None and said >= arrived.replace(second=0, microsecond=0)


def keep_poller(place: Place, log) -> None:
    """Start the crew's poller unless one runs: without one no line of any kind goes out until some
    session starts. It has a session of its own, as `event_poller.start_poller` gives it."""
    if place.events:
        said = ep.ensure(place.crew_file.parent.parent)
        if said.endswith("started"):
            log(said)


# --- the update ----------------------------------------------------------------------------------


def _env() -> dict:
    env = {k: os.environ[k] for k in UPDATE_ENV if os.environ.get(k)}
    return {"LANG": "C.UTF-8", **env}


def _call(line: str, seconds: float, out, hold: tuple = ()) -> int | None:
    """The exit code of one command line of the crew file, no shell; None when it did not run or was
    ended at its time, with its whole process group. It inherits `hold`."""
    try:
        proc = subprocess.Popen(
            shlex.split(line),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            cwd=str(Path.home()),  # never the checkout, whose branch changes
            env=_env(),
            pass_fds=hold,
            start_new_session=True,
        )
    except (OSError, ValueError, IndexError):
        return None
    try:
        return proc.wait(timeout=max(0.0, seconds))
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return None


def _version(line: str) -> str | None:
    """What a tool's `version` line prints when that is a version and nothing else."""
    with tempfile.TemporaryFile() as out:
        if _call(line, VERSION_S, out) != 0:
            return None
        out.seek(0)
        text = out.read(200).decode("utf-8", "replace").strip()
    return text if VERSION.fullmatch(text) else None


def versions(tools: list) -> list[dict]:
    """Each tool with the version it has now, all asked at the same time."""
    if not tools:
        return []
    with ThreadPoolExecutor(len(tools)) as pool:
        found = list(pool.map(lambda t: _version(t["version"]), tools))
    return [
        {"name": t["name"], "before": v, "after": None, "failed": None}
        for t, v in zip(tools, found)
    ]


def _launch(path: Path) -> None:
    """The update's process. It inherits the lock this one took, and so does each tool it runs: a
    tool that outlives it still counts as the update, so no second one is started beside it."""
    fd = os.open(str(path.with_suffix(".lock")), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "update", str(path), str(fd)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=str(Path.home()),
            env=_env(),
            pass_fds=(fd,),
            start_new_session=True,
        )
    finally:
        os.close(fd)


def _held(path: Path) -> bool:
    """Whether the update's process or a tool of it lives. Without the file it never started."""
    try:
        fd = os.open(str(path.with_suffix(".lock")), os.O_RDWR)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(fd)
    return False


def update(path: Path, lock: int) -> None:
    """The update's own process: each tool in turn until the run's time is over, then the outcome.
    What the tools print stays beside the run."""
    run = json.loads(path.read_text(encoding="utf-8"))
    end = time.monotonic() + min(run["ends_at"] - time.time(), TABLE[UPDATE].lasts_s)
    failed = []
    fd = os.open(str(path.with_suffix(".log")), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "ab") as out:
        for tool in run["tools"]:
            left = end - time.monotonic()
            failed.append(left <= 0 or _call(tool["run"], left, out, (lock,)) != 0)
    found = [
        {**v, "after": new["before"], "failed": bad}
        for v, new, bad in zip(run["versions"], versions(run["tools"]), failed)
    ]
    _save(path.with_suffix(".update"), {"versions": found})


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != UPDATE:
        sys.exit("usage: crew_commands.py update RUN LOCK_FD (started by the collector)")
    update(Path(sys.argv[2]), int(sys.argv[3]))
