#!/usr/bin/env python3
"""A companion's wish to move a work item, carried out on this machine: one move per wish, by the
rules a session meets, and one result.

`crew_answers.py` `Applier` hands an entry of kind `wish` to `Wishes.take` every two seconds until it
has a result (docs/board.md § The crew in weside: the entry, the files, the results). `Wishes` lives in
the collector and never has the access to the ticketing system. For each wish, and every `PROBE_S`
to look at the access, it starts a helper: this file, run by the command of the access file, which
sets the token in the helper's environment. The helper takes the token out before it starts anything.

**The access file** `~/.weside/crew/ticket-access.json` is laid down by a person and is the switch:
without it no wish is offered and none is carried out. A list, one object a crew: `folder` (the main
checkout as a real path), `address`, `account`, `command` (the arguments the helper is started
with, e.g. `["vault", "run", "--"]`), `variable` (the name of the variable that command sets). No secret
is in it. It counts only while it and its folder are the person's own and nobody else may write them.

**The state of the access** is `<state dir>/crew/wish-access.json`: `checked_at`, `worked_at`, `gap`
(`locked`: the helper never said that it started with a token; `refused`, `unreachable`:
`ticket_rest.py`), `since`, `started` (the word of the last helper). The helper writes it, the
collector only while no helper runs. The offer (`may_wish`) and the source `work_item_writes` begin
once the access has worked; a gap after that keeps the offer. A wish waits as long as a gap stands.

**The order of one wish**, one at a time. Its file `<circle id>.wishes/<entry id>.json` is the start
mark and later holds the result; the trigger never stands in it.

1. Read the ticket; check the right (`WISH_RIGHTS`) and the rules (`board.ENTRY_RULES`).
2. Read its state again: it must still be the one the wish started from.
3. Write the start mark, durably. From here on the state decides after a stop: at the start → step
   4, or `expired` past its time; in the wanted state → step 5; anywhere else → `moved_meanwhile`.
4. Move.
5. Read back, then note `moved_at` in the mark. From here on the wish is `done` wherever the ticket
   goes next: only the steps below still run, and it is never moved a second time.
6. The comment, unless one with this entry id is there, or the ticket was deleted since.
   Where the system does not take it, 7 and 8 still run, and the wish waits without a result
   until its time is over; then it is `done`.
7. The row in the local transitions log, unless one with this entry id is there or a newer one of
   the same item: an old row behind it would pass for the last move. Looked up and written under the
   lock of `board.py move`.
8. The ticket's record in the snapshot, as the ticket stands now.
9. The result, which the collector lays beside the entry.

What stays open: someone else's move between 2 and 4 is missed, the ticketing system has no compare
and set. A stop between the read back and `moved_at` leaves the state to decide: a ticket somebody
has moved on in that moment ends as `moved_meanwhile`, one somebody put back is moved again. After a
move of the board to another machine nothing goes on here, also not a comment that was still due.

**Without a detail of its own** a wish does not end as refused: `REFUSALS` in `board.py` names the rules,
`Refused` here the rest. What fails on this machine (git cannot fetch, a lock) is no result:
it is tried again in a minute.

Two runs: `wishes.lock`, held by the helper; it is told by the lock, not by the collector's memory,
so a new collector starts none beside it. The helper belongs to the collector's process group and
ends with the service · Human: the board says since when wishes wait and why.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import stat
import sys
import tempfile
import time
import traceback
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import board as boardlib  # noqa: E402
import crew as crew_mod  # noqa: E402
import crew_commands as cc  # noqa: E402
import flow_intervals as fi  # noqa: E402
import risk_runner  # noqa: E402
import ticket_rest  # noqa: E402
import ticket_snapshot  # noqa: E402
from crew_terminal_answers import clean  # noqa: E402

KIND = "wish"
SOURCE, PROBE_S = "work_item_writes", 300


class Act(NamedTuple):
    to: str
    starts: tuple  # the states it may start from


ACTS = {
    "park": Act("on_hold", ("backlog", "selected", "in_progress", "in_review", "in_test")),
    "wake": Act("backlog", ("on_hold",)),
    "select": Act("selected", ("backlog", "on_hold")),
    "to_backlog": Act("backlog", ("selected", "in_progress", "in_review", "in_test")),
}
# Who may wish what: a role of the crew file for every item, any other member for the items of its
# own components. Everyone else nothing.
WISH_RIGHTS = {"product": tuple(ACTS), "coordinator": tuple(ACTS)}
OWN_COMPONENTS = ("park", "wake")

FIELDS = cc.ENVELOPE | {"act", "from_state"}
TRIGGER_CHARS = 200
LASTS_S = 7 * 86400
PARKED = ("on_hold", "done")  # the snapshot's section `board`
LOCK = "wishes"  # `wishes.lock`
STATE = "wish-access.json"
HELPER_S = 600  # a helper ends itself; the collector ends one that does not
AGAIN_S, PAUSE_S = 60, (5, 300)
SETTLE = 3  # so often a move is read back, a second apart
VARIABLE = re.compile(r"[A-Z][A-Z0-9_]*")
LATER = 75  # the exit of a helper that has no result yet


class AccessFileError(Exception):
    """The access file is there and does not count; the message holds none of its values."""


class Refused(Exception):  # noqa: N818 (an outcome, not an error of the program)
    """A wish that is not carried out, by its name in weside's closed list."""

    def __init__(self, name: str, state: str | None = None):
        super().__init__(name)
        self.name, self.state = name, state


class LaterError(Exception):
    """Nothing can be said of the wish now; tried again."""


# --- who may -------------------------------------------------------------------------------------


def role_of(crew: dict, slug: str) -> str | None:
    roles = crew.get("roles") or {}
    return next((r for r in (*WISH_RIGHTS, *crew_mod.ROLE_KEYS) if roles.get(r) == slug), None)


def _selects(crew: dict, role: str, root: Path) -> bool:
    """Whether `board.rule_selector` lets this role select on this machine: with several humans
    only product, where the machine's own human runs it."""
    if not crew_mod.several_humans(crew):
        return True
    human = crew_mod.current_human(crew, env={}, cwd=root)
    return role == "product" and bool(human) and "product" in crew_mod.runs(crew, human[0])


def may_wish(crew: dict, slug: str, root: Path) -> dict:
    """act → `all`, or the components whose items; empty for a member that may wish nothing."""
    role = role_of(crew, slug) or ""
    every = WISH_RIGHTS.get(role)
    if every:
        return {a: "all" for a in every if a != "select" or _selects(crew, role, root)}
    entry = crew_mod.members(crew).get(slug) or {}
    own = [c for c in entry.get("components") or [] if isinstance(c, str)]
    return dict.fromkeys(OWN_COMPONENTS, own) if own else {}


def _same(name: str) -> str:
    folded = unicodedata.normalize("NFC", name.strip()).casefold()
    return unicodedata.normalize("NFC", folded)


def author_of(crew: dict, entry: dict) -> tuple[str, str]:
    """(slug, name) of the one member with the author's name; two, or none, are nobody."""
    author = entry.get("author")
    said = author.get("through") if isinstance(author, dict) else None
    if isinstance(said, str) and said.strip():
        names = {s: str(e.get("name") or s) for s, e in crew_mod.members(crew).items()}
        fits = [(s, n) for s, n in names.items() if _same(n) == _same(said)]
        if len(fits) == 1:
            return fits[0]
    raise Refused("author_unknown")


# --- the access ----------------------------------------------------------------------------------


class Access(NamedTuple):
    address: str
    account: str
    command: list
    variable: str


def _own(info: os.stat_result) -> bool:
    return info.st_uid == os.geteuid() and not info.st_mode & 0o022


def _entries_of(path: Path):
    """What the access file holds; None without one."""
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AccessFileError(f"it cannot be opened ({type(exc).__name__})") from None
    with os.fdopen(fd, "rb") as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode) or not _own(info) or not _own(path.parent.stat()):
            raise AccessFileError("it or its folder is not only yours to write")
        try:
            return json.loads(fh.read().decode("utf-8"))
        except (ValueError, RecursionError):
            raise AccessFileError("it is no JSON") from None


def access_of(root: Path) -> Access | None:
    """The access of the crew whose main checkout is `root`; None where the file names none."""
    found = _entries_of(Path.home() / ".weside" / "crew" / "ticket-access.json")
    if found is None:
        return None
    if not isinstance(found, list) or not all(isinstance(e, dict) for e in found):
        raise AccessFileError("it is no list of objects")
    mine = [e for e in found if e.get("folder") == os.path.realpath(root)]
    if not mine:
        return None
    if len(mine) > 1 or set(mine[0]) != {"folder", *Access._fields}:
        raise AccessFileError("this crew's part is there twice, or its fields are others")
    access = Access(*(mine[0][f] for f in Access._fields))
    try:
        ticket_rest.address_of(access.address)
    except ticket_rest.AddressError as exc:
        raise AccessFileError(str(exc)) from None
    fits = {
        "account": isinstance(access.account, str) and bool(access.account.strip()),
        "command": isinstance(access.command, list)
        and bool(access.command)
        and all(isinstance(a, str) and a and "\0" not in a for a in access.command),
        "variable": isinstance(access.variable, str)
        and bool(VARIABLE.fullmatch(access.variable))
        and access.variable not in cc.UPDATE_ENV
        and not access.variable.startswith(("PYTHON", "LD_", "GIT_")),
    }
    wrong = [name for name, ok in fits.items() if not ok]
    if wrong:
        raise AccessFileError(f"field {wrong[0]!r} has no value it can have")
    return access


def state_of_access(folder: Path) -> dict:
    found = cc._json(folder / STATE)
    empty = dict.fromkeys(("checked_at", "worked_at", "gap", "since", "started", "fault"))
    return {**empty, **(found if isinstance(found, dict) else {})}


def _note(folder: Path, now: float, gap: str | None) -> None:
    """The access was tried at `now`: it worked, or `gap` says why not."""
    was, at = state_of_access(folder), cc.iso(now)
    since = (was["since"] if was["gap"] else None) or at
    what = {"gap": gap, "since": since} if gap else {"gap": None, "since": None, "worked_at": at}
    cc._save(folder / STATE, {**was, "checked_at": at, **what})


def offered(folder: Path, root: Path) -> dict | None:
    """The state of the access where this crew's machine carries wishes out, else None: no access
    file, one that does not count, or an access that never worked yet."""
    try:
        if access_of(root) is None:
            return None
    except AccessFileError:
        return None
    found = state_of_access(folder)
    return found if found["worked_at"] else None


# --- the entry -----------------------------------------------------------------------------------


class Wish(NamedTuple):
    act: str
    key: str
    start: str
    trigger: str | None

    @property
    def to(self) -> str:
        return ACTS[self.act].to


def read_wish(entry: dict, entry_id: str) -> Wish:
    """The wish of an entry, or `Refused` for one that is none of the contract. The trigger is one
    line without a control character; a park without one is for the rule to refuse."""
    act, target, text = entry.get("act"), entry.get("target"), entry.get("text")
    known = ACTS.get(act) if isinstance(act, str) else None
    fits = (
        not set(entry) - FIELDS
        and entry.get("entry_id") == entry_id
        and known is not None
        and entry.get("from_state") in known.starts
        and isinstance(target, dict)
        and set(target) == {"kind", "key"}
        and target["kind"] == "work_item"
        and isinstance(target["key"], str)
        and (
            text is None
            or (act == "park" and isinstance(text, str) and len(text) <= TRIGGER_CHARS)
        )
        and fi.parse_ts(entry.get("created_at")) is not None
    )
    if not fits:
        raise Refused("unreadable")
    trigger = " ".join(clean(text).split()) if text else ""
    try:
        trigger.encode("utf-8")
    except UnicodeEncodeError:
        raise Refused("unreadable") from None
    return Wish(act, target["key"], entry["from_state"], trigger or None)


def wish_file(file: Path) -> Path:
    return file.parent.with_name(f"{file.parent.name.split('.')[0]}.wishes") / file.name


def _in_time(file: Path, entry: dict, now: float) -> bool:
    return cc.time_left(entry, file.stat().st_mtime, now, LASTS_S) is not None


# --- in the collector ----------------------------------------------------------------------------


class Helper(NamedTuple):
    proc: object
    word: str
    entry_id: str | None
    since: float


class Wishes:
    """The wishes of the circles in the folder of `commands`. What it keeps in memory only paces the
    helpers: everything that counts is in the files."""

    def __init__(self, commands: cc.Commands):
        self.commands, self.folder, self.log = commands, commands.folder, commands.log
        self.helper: Helper | None = None
        self.probe_at = self.not_before = 0.0
        self.pause = 0
        self.later: dict = {}  # entry id → not before
        self.waits: dict = {}  # entry id → why it waited last
        self.said: str | None = None  # what the log says of the access file

    def clock(self) -> float:
        return self.commands.clock()

    def root(self) -> Path:
        return main_checkout(self.commands.place().crew_file)

    def access(self, root: Path) -> Access | None:
        said, found = None, None
        try:
            found = access_of(root)
        except AccessFileError as exc:
            said = f"ticket-access.json does not count: {exc}"
        if said and said != self.said:
            self.log(said)
        self.said = said
        return found

    def busy(self) -> bool:
        """Whether a helper runs, one of an earlier collector too."""
        return self.helper is not None or cc._held(self.folder / LOCK)

    def take(self, file: Path, entry: dict, board: Path, home: int | None) -> tuple | None:
        """Bring the wish on by what is due; its result `(result, detail, at, state)` once there is
        one."""
        path, circle = wish_file(file), file.parent.name.split(".")[0]
        mark = cc._json(path)
        if isinstance(mark, dict) and mark.get("result"):
            return mark["result"], mark["detail"], mark["at"], mark["detail_state"]
        if self.commands.moved(circle) or (self.helper and self.helper.entry_id == file.stem):
            return None
        now, begun = self.clock(), path.exists()
        try:
            if not begun:  # once it has begun only the helper knows what became of it
                read_wish(entry, file.stem)
                if int(circle) != home:  # no other circle was offered one
                    raise Refused("unknown_item")
        except Refused as exc:
            self.log(f"wish {file.stem}: refused, {exc.name}")
            return "refused", exc.name, None, None
        if self.busy():
            return None
        if not begun and not _in_time(file, entry, now):
            self.log(f"wish {file.stem}: expired")
            return "expired", None, None, None
        due = now >= max(self.not_before, self.later.get(file.stem, 0))
        if due and not self.start("apply", board, file, entry["document_id"]):
            self.later[file.stem] = now + AGAIN_S
        return None

    def watch(self, board: Path) -> None:
        """One look at the helper, and at the access when that is due."""
        self.look()
        now = self.clock()
        if now >= self.probe_at and not self.busy():
            self.probe_at = now + (PROBE_S if self.start("probe", board) else AGAIN_S)
            self.later = {k: at for k, at in self.later.items() if at > now}
            self.waits = {k: why for k, why in self.waits.items() if why}
            for old in self.folder.glob("*.wishes/*.json"):
                with contextlib.suppress(OSError):
                    if now - old.stat().st_mtime > cc.KEEP_S:
                        old.unlink()

    def start(self, verb: str, board: Path, *of) -> bool:
        """Start a helper; False where the crew has no access that counts."""
        root = self.root()
        access = self.access(root)
        if access is None:
            return False
        word, entry_id = uuid.uuid4().hex, of[0].stem if of else None
        place = [str(self.folder), str(board), str(root), word, cc.LOCK_FD]
        own = [sys.executable, str(Path(__file__).resolve()), verb, *place, *map(str, of)]
        try:
            proc = cc._launch(self.folder / LOCK, [*access.command, *own], own_session=False)
        except BlockingIOError:
            return True
        except OSError as exc:
            self.log(f"the command of ticket-access.json does not start ({type(exc).__name__})")
            self.gap_stands("locked")
            return True
        self.helper = Helper(proc, word, entry_id, self.clock())
        return True

    def look(self) -> None:
        if self.helper is None:
            return
        proc, word, entry_id, since = self.helper
        code = proc.poll()
        if code is None:
            over = self.clock() - since - HELPER_S
            if over > 60:
                proc.kill()
            elif over > 30:
                proc.terminate()
            return
        self.helper = None
        found = state_of_access(self.folder)
        what = f"wish {entry_id}" if entry_id else "the access"
        if found["started"] != word:
            if not cc._held(self.folder / LOCK):
                self.log(f"{what}: the helper got no token (exit {code})")
                self.gap_stands("locked")
            return
        if code == LATER and found["fault"] and self.waits.get(entry_id) != found["fault"]:
            self.log(f"{what}: waits, {found['fault']}")  # once, not with every try
        elif code not in (0, LATER):
            self.log(f"{what}: the helper ended with {code} ({found['fault']})")
        self.waits[entry_id] = found["fault"]
        if found["gap"]:
            self.gap_stands()
            if entry_id:  # it may be this one ticket: the other wishes go first
                self.later[entry_id] = self.not_before + AGAIN_S
        else:
            self.pause, self.not_before = 0, 0.0
            if entry_id and code:
                self.later[entry_id] = self.clock() + AGAIN_S

    def gap_stands(self, gap: str | None = None) -> None:
        """No helper for a while, longer each time; `gap` is written where no helper could."""
        now = self.clock()
        if gap:
            _note(self.folder, now, gap)
        self.pause = min(max(2 * self.pause, PAUSE_S[0]), PAUSE_S[1])
        self.not_before = now + self.pause


def main_checkout(crew_file: Path) -> Path:
    return crew_mod._main_worktree_dir(crew_file).parent


# --- the helper ----------------------------------------------------------------------------------


class Carrier:
    """The helper's work, with the token inside `tickets`."""

    def __init__(self, folder: Path, board: Path, root: Path, tickets, clock=time.time):
        self.folder, self.root, self.tickets, self.clock = folder, root, tickets, clock
        self.board, self.state = board, boardlib.StateDir(board)
        self.crew_file, self.crew = crew_mod.find_and_load(root)
        if self.crew is None:
            raise LaterError("no crew")

    # the access

    def probe(self) -> None:
        """Whether the access may read, move and comment in the crew's project."""
        project = self.project()
        if not project:
            raise ticket_rest.AccessError("refused", "the config names no project")
        if not self.tickets.may(project, ticket_rest.READ, *ticket_rest.WRITE):
            raise ticket_rest.AccessError("refused", "a right is missing")
        _note(self.folder, self.clock(), None)

    def project(self) -> str | None:
        config = cc._json(self.root / ".weside" / "config.json")
        ticketing = config.get("ticketing") if isinstance(config, dict) else None
        key = ticketing.get("project_key") if isinstance(ticketing, dict) else None
        return key if isinstance(key, str) and key else None

    # one wish

    def apply(self, file: Path, machine: str) -> None:
        path, entry = wish_file(file), cc._json(file)
        if not self.ours(file, machine):
            return
        mark = cc._json(path)
        started = path.exists()
        if isinstance(mark, dict) and mark.get("result"):
            return
        try:
            wish = read_wish(entry, file.stem)
            if not started:
                mark = self.begin(file, entry, wish, machine)
                if mark is None:
                    return
            elif not isinstance(mark, dict) or "moved_at" not in mark:
                # begun, and nobody can read how far: the state decides
                try:
                    mark = self.mark_of(wish, author_of(self.crew, entry)[1])
                except Refused:
                    raise LaterError("begun, and the crew file has changed since") from None
            self.carry(file, entry, wish, mark, machine)
        except Refused as exc:
            if isinstance(mark, dict) and mark.get("moved_at"):
                raise LaterError(f"moved, and then {exc.name}") from None
            if self.tickets.answered and state_of_access(self.folder)["gap"] != "refused":
                _note(self.folder, self.clock(), None)
            self.end(path, mark, "refused", exc.name, exc.state)

    def ours(self, file: Path, machine: str) -> bool:
        """Whether the entry is still there and the board still this machine's."""
        entry = cc._json(file)
        return (
            isinstance(entry, dict)
            and entry.get("document_id") == machine
            and not cc._other_machine(self.folder, file.parent.name.split(".")[0])
        )

    def end(self, path: Path, mark, result: str, detail=None, state=None) -> None:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        what = {"result": result, "detail": detail, "detail_state": state}
        kept = mark if isinstance(mark, dict) else {}
        cc._save(path, {**kept, **what, "at": cc.iso(self.clock())})

    def read(self, key: str) -> tuple[dict, str | None, float]:
        """(the ticket, its state on the board, when it was read). Of several states that share its
        status it is the one of the board's own last row."""
        at = self.clock()
        try:
            issue = self.tickets.read(key)
        except ticket_rest.GoneError:
            raise Refused("unknown_item") from None
        status = issue["fields"]["status"]["name"]
        last = (self.state.last_rows().get(key) or {}).get("to")
        return issue, crew_mod.state_of_status(self.crew, status, last), at

    def read_begun(self, wish: Wish, mark: dict, entry_id: str) -> tuple:
        """`read` for a wish that has begun: a status the wanted state shares is the wanted state,
        since the wish's own row comes last; a newer row of somebody else counts before that."""
        issue, state, at = self.read(wish.key)
        status = issue["fields"]["status"]["name"]
        if crew_mod.state_of_status(self.crew, status, wish.to) == wish.to:
            newer = self.rows(wish.key)[mark["rows"] :]
            if all(r.get("entry_id") == entry_id for r in newer):
                state = wish.to
        return issue, state, at

    def snapshot(self, issue: dict, state: str | None, at: float) -> None:
        moment = datetime.fromtimestamp(at, timezone.utc)
        ticket_snapshot.write_one(self.board, issue, moment, state in PARKED)

    def elsewhere(self, issue: dict, state: str | None, at: float) -> Refused:
        self.snapshot(issue, state, at)
        return Refused("moved_meanwhile", state)

    def status_of(self, state: str) -> str:
        """The ticketing system's name of a state; `Refused` where it has none."""
        states = (self.crew.get("board") or {}).get("states") or {}
        name = states.get(state) or crew_mod.DEFAULTS["board"]["states"][state]
        if not name:
            raise Refused("not_possible_there")
        return name

    def begin(self, file: Path, entry: dict, wish: Wish, machine: str) -> dict | None:
        """Steps 1 to 3: the start mark on disk, `Refused`, or None where nothing may begin now."""
        project = self.project()
        if not project:
            raise LaterError("the config names no project")
        if (
            boardlib._key_failure(self.crew, wish.key, "move")
            or wish.key.rsplit("-", 1)[0] != project
        ):
            raise Refused("unknown_item")
        slug, name = author_of(self.crew, entry)
        reach = may_wish(self.crew, slug, self.root).get(wish.act)
        if not reach:
            raise Refused("role_may_not")
        issue, state, at = self.read(wish.key)
        record = next(r for part in ticket_snapshot.records([issue]) for r in part.values())
        if reach != "all" and not set(reach) & set(record.get("components") or []):
            raise Refused("role_may_not")
        if state != wish.start:
            raise self.elsewhere(issue, state, at)
        move = self.rules(wish, slug, record.get("epic"))
        issue, state, at = self.read(wish.key)
        if state != wish.start:
            raise self.elsewhere(issue, state, at)
        if crew_mod.same_status(self.crew, wish.start, wish.to):
            raise Refused("not_possible_there")  # no ticket could show whether it was moved
        if self.tickets.step(wish.key, self.status_of(wish.to)) is None:
            raise Refused("not_possible_there")
        path = wish_file(file)
        if not self.ours(file, machine):
            return None
        if not _in_time(file, entry, self.clock()):
            self.end(path, None, "expired")
            return None
        mark = self.mark_of(wish, name)
        mark["extra"] = {k: v for k, v in move.extra.items() if k != "reopen"}
        mark["selected"] = boardlib._select_comment(move) if wish.to == "selected" else None
        cc._mark(path, mark)
        return mark

    def mark_of(self, wish: Wish, name: str) -> dict:
        with self.state.locked():
            rows = len(self.rows(wish.key))
        return {
            "started_at": self.clock(),
            "from": wish.start,
            "to": wish.to,
            "by": name,
            "names": [self.status_of(wish.start), self.status_of(wish.to)],
            "rows": rows,  # of this item in the transitions log: a later one is newer than the move
            "extra": {},
            "selected": None,
            "moved_at": None,
            "result": None,
        }

    def rules(self, wish: Wish, slug: str, epic: str | None):
        """The entry rules of the target state, as `board.py move` and `select` run them, in the
        author's role and from the state the ticket has; `Refused` by the name of the first that fails."""
        ref = risk_runner.crew_ref(self.root, self.crew)
        args = SimpleNamespace(reopen=wish.trigger, epic=epic, refiner=False)
        plan = f"docs/plans/{wish.key}-story.md"

        def run(root: Path, plans=None):
            m = boardlib.Move(self.state, wish.key, wish.to, root, root / plan, self.crew, args)
            m.source, m.role, m.epic_plans = wish.start, role_of(self.crew, slug), plans
            refused = boardlib.refusal(m)
            if refused:
                raise Refused(refused[1])
            return m

        if wish.to == "on_hold":
            return run(self.root)
        if not risk_runner.fetch_rules(str(self.root), ref, risk_runner.plain_git):
            raise LaterError(f"{ref} cannot be fetched")
        if wish.to == "backlog":
            return run(self.root, boardlib._epics_on_ref(self.root, ref, epic) if epic else [])
        with _tree(self.root, ref) as tree:  # the Ready gate reads files, and receipts run in them
            return run(tree)

    def carry(self, file: Path, entry: dict, wish: Wish, mark: dict, machine: str) -> None:
        """Steps 4 to 9."""
        path = wish_file(file)
        if not mark["moved_at"]:
            issue, state, at = self.read_begun(wish, mark, file.stem)
            if state == wish.start:
                if not self.ours(file, machine):
                    return
                if not _in_time(file, entry, self.clock()):
                    self.end(path, mark, "expired")
                    return
                self.move(wish, mark, file.stem)
                issue, state, at = self.read_back(wish, mark, file.stem)
            if state != wish.to:
                raise self.elsewhere(issue, state, at)
            mark["moved_at"] = self.clock()
            cc._save(path, mark)
        commented = True
        try:
            if not self.tickets.commented(wish.key, file.stem):
                self.tickets.comment(wish.key, self.comment(wish, mark, file.stem))
        except ticket_rest.GoneError:
            pass  # deleted since: it was moved all the same
        except ticket_rest.TurnedDownError:
            commented = False
        self.row(wish, mark, file.stem)
        with contextlib.suppress(Refused):
            self.snapshot(*self.read(wish.key))
        if not commented and _in_time(file, entry, self.clock()):
            raise LaterError("the ticketing system does not take the comment")
        _note(self.folder, self.clock(), None)
        self.end(path, mark, "done")

    def move(self, wish: Wish, mark: dict, entry_id: str) -> None:
        try:
            step = self.tickets.step(wish.key, self.status_of(wish.to))
            if step is None:
                raise Refused("not_possible_there")
            self.tickets.move(wish.key, wish.to, step)
        except ticket_rest.GoneError:
            raise Refused("unknown_item") from None
        except ticket_rest.TurnedDownError:
            if self.read_begun(wish, mark, entry_id)[1] == wish.start:
                raise Refused("not_possible_there") from None

    def read_back(self, wish: Wish, mark: dict, entry_id: str) -> tuple:
        for n in range(SETTLE):
            if n:
                time.sleep(1)
            found = self.read_begun(wish, mark, entry_id)
            if found[1] != wish.start:
                return found
        raise LaterError("the ticket does not show the move yet")

    def comment(self, wish: Wish, mark: dict, entry_id: str) -> list:
        lines = [
            "A companion moved this on its person's wish from weside.",
            f"Companion: {mark['by']}. The crew's machine carried it out.",
            "From {} to {}.".format(*mark["names"]),
        ]
        if wish.act == "park" and wish.trigger:
            lines.append(f"What wakes it, in {mark['by']}'s words: {wish.trigger}")
        return [*lines, f"Wish {entry_id}", *([mark["selected"]] if mark["selected"] else [])]

    def rows(self, key: str) -> list:
        return [r for r in self.state.transitions() if r.get("key") == key]

    def row(self, wish: Wish, mark: dict, entry_id: str) -> None:
        with self.state.locked():
            rows = self.rows(wish.key)
            if len(rows) > mark["rows"] or any(r.get("entry_id") == entry_id for r in rows):
                return
            self.state.append_transition(
                {
                    "key": wish.key,
                    "from": wish.start,
                    "to": wish.to,
                    "ts": cc.iso(mark["moved_at"]),
                    "by": mark["by"],
                    "via": "weside",
                    "entry_id": entry_id,
                    **mark["extra"],
                    **({"reopen": wish.trigger} if wish.act == "park" else {}),
                    "ticket": "moved",
                }
            )


@contextlib.contextmanager
def _tree(root: Path, ref: str):
    """A whole checkout of `ref`, gone afterwards: the main checkout may stand anywhere."""
    folder = tempfile.mkdtemp(prefix="we-wish-tree-")
    git, tree = risk_runner.plain_git, Path(folder) / "wt"
    try:
        if git(str(root), "worktree", "add", "--detach", str(tree), ref, timeout=300) is None:
            raise LaterError(f"no checkout of {ref}")
        yield tree
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        git(str(root), "worktree", "prune")


def _hold(folder: Path, number: str) -> bool:
    """Keep the lock the collector took for this helper. The command before it may have closed what
    it inherited: then the lock is taken anew, and another helper that has it goes first."""
    path = (folder / LOCK).with_suffix(".lock")
    there = path.stat()
    with contextlib.suppress(OSError, ValueError):
        found = os.fstat(int(number))
        if (found.st_dev, found.st_ino) == (there.st_dev, there.st_ino):
            return True
    fd = os.open(str(path), os.O_RDWR)  # open until this process ends
    for _ in range(10):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:  # the collector gives its own hold back only after it started this one
            time.sleep(0.1)
    return False


def _ends(folder: Path):
    """What ends the helper on a signal; its own time limit leaves its reason."""

    def end(number, _frame) -> None:
        if number == signal.SIGALRM:
            why = f"not done within {HELPER_S} seconds"
            cc._save(folder / STATE, {**state_of_access(folder), "fault": why})
        sys.exit(LATER)

    return end


def _fault(exc: Exception) -> str:
    """Where it went wrong, without a word of the error's own."""
    at = traceback.extract_tb(exc.__traceback__)[-1]
    return f"{type(exc).__name__}, {Path(at.filename).name}:{at.lineno}"


def main(argv: list, open_=None) -> int:
    """The helper: `probe` or `apply`, started by `Wishes.start`."""
    verb, folder, board, root, word, number, *of = argv
    folder, root = Path(folder), Path(root)
    access = access_of(root)
    token = os.environ.pop(access.variable, "") if access else ""
    for name in set(os.environ) - set(cc.UPDATE_ENV):
        del os.environ[name]  # nothing the command before it knows goes to git or a risk command
    if not _hold(folder, number) or not token:
        return LATER
    signal.signal(signal.SIGTERM, _ends(folder))
    signal.signal(signal.SIGALRM, _ends(folder))
    signal.alarm(HELPER_S)
    os.chdir(root)
    cc._save(folder / STATE, {**state_of_access(folder), "started": word, "fault": None})
    try:
        tickets = ticket_rest.Tickets(access.address, access.account, token, open_)
        carrier = Carrier(folder, Path(board), root, tickets)
        if verb == "probe":
            carrier.probe()
        else:
            carrier.apply(Path(of[0]), of[1])
    except ticket_rest.AccessError as exc:
        _note(folder, time.time(), exc.gap)
        return LATER
    except LaterError as exc:
        cc._save(folder / STATE, {**state_of_access(folder), "fault": str(exc)})
        return LATER
    except Exception as exc:
        cc._save(folder / STATE, {**state_of_access(folder), "fault": _fault(exc)})
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 7 or sys.argv[1] not in ("probe", "apply"):
        sys.exit("usage: crew_wishes.py probe|apply … (started by the collector)")
    sys.exit(main(sys.argv[1:]))
