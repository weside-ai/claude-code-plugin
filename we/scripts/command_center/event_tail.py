#!/usr/bin/env python3
"""A session's event tail: delivers the event lines routed to its roles into its inbox socket.

One tail per Claude Code session of a crew member, or of a master without one (``WE_ROLE=master``,
no ``WESIDE_COMPANION``), keyed by the session's inbox socket, started by
``hooks/events_on_start.py``. It calls no API: it reads the poller's files
(``event_poller.py``) and writes into its own session only.

Lifecycle
    ``run`` takes a non-blocking ``flock`` on ``<dir>/tails/<socket key>.lock`` (one tail per
    socket; a second start exits). The inbox token comes from ``CLAUDE_CODE_MESSAGING_TOKEN`` and
    is removed from the environment at start: it never reaches argv or a file. A session that is
    neither a member (``WESIDE_COMPANION`` the crew knows) nor a master gets no tail; a worker never
    (its starter hears from it). A master's tail has ``member`` null and no roles: it receives only
    rows addressed to its session as ``epic_master`` (``epic_owner.py``); a member's tail never takes
    such a row. The socket gone (the file, or
    ``ECONNREFUSED``/``ENOENT`` on delivery) → the presence file is removed and the tail exits.

    ``/clear`` gives the window a new session id while its tail runs on: the start hook leaves the
    new one in ``tails/<socket key>.session`` (``hand_over``) and the tail serves it from its next
    cycle. The presence then names it as ``current_session``; ``session_id`` stays the id the tail
    started with, which the board line of a master may still carry.

    The crew's events folder becomes another one when its repo gets an address (``event_poller.py``
    ``moved``): the tail leaves the old one and goes on in the new one.

Per cycle (15 s)
    Write ``presence/<socket key>.json``: ``name`` (the socket key), ``member``, ``session_id``
    (the poller skips this session for an event about itself), ``roles`` (every
    crew role key bound to the member), ``parked`` (this session's board line has state
    ``parked``), ``heartbeat``. Then read the event rows (``events.jsonl``, its ``.1`` first) past
    the cursor and keep those addressed to this session (``to[].session``). Per row, in order:

    - a ``crew_command`` (``command``): only for the session the row names and before its latest
      time, at most once also over a restart: it is marked as taken before it goes out. Its ledger
      row carries ``object`` and ``session_id`` too, its ``reason`` is ``delivered``, ``lapsed``,
      ``repeated``, ``other session``, ``unreadable``, ``not delivered`` or ``gone`` (nobody took the
      connection, so the poller may address the session's next tail). A tail that does not
      know the kind writes ``not routed``. A ``crew_message`` goes the same way, to a parked session too;
    - a kind the current ``events:`` block does not route to one of the member's roles (or to the
      member, or to ``epic_master``; a damage row also as ``coordinator``, an escalated open prompt
      also as ``machinery``) → ledger row ``not routed``, no line;
    - a repeat of an open prompt that is answered by now (``answered``: the poller's episode is
      gone, or the row is older than ``REPEAT_KEEP_S``) → ledger row ``answered``, no line; one still open
      goes out as a line to the ``starter`` or the coordinator, never into a digest;
    - the same kind and object delivered within ``fold_s`` → ledger row ``folded``, no line;
    - a ``digest`` route → kept; once an hour all kept lines go as one line;
    - else one line (``event_routes.render``) into the socket, then the ledger row, then the
      cursor. A crash between the line and the cursor repeats one line at most; the fold catches it.

Files: ``tails/<socket key>.json`` (cursor, fold memory, digest), ``ledger.jsonl`` (``{id, to,
delivered, delivered_at, reason}``), the presence file. Delivery is ``worker_supervisor.deliver``
(auth line, then one user line).

Usage:
  event_tail.py run --root DIR       the tail of this session (socket and token from the environment)
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import functools
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import crew as crew_mod  # noqa: E402
import event_poller as ep  # noqa: E402
import event_routes as routes_mod  # noqa: E402
from event_sources import COMMAND, MESSAGE, epoch, event_id, iso  # noqa: E402
from worker_supervisor import deliver  # noqa: E402

CYCLE_S = 15
DIGEST_S = 3600
FOLD_KEEP = 200
REPEAT_KEEP_S = 300


def socket_key(socket_path: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(socket_path))[:80] or "session"


class SessionGoneError(Exception):
    """The session's socket is gone."""


class Tail:
    def __init__(
        self,
        root: Path,
        folder: Path,
        socket_path: str,
        token: str,
        member: str | None,
        roles: list[str],
        *,
        session_id: str = "",
        clock: Callable[[], float] = time.time,
        send: Callable[[str, str, str], None] = deliver,
    ):
        self.root, self.dir = Path(root), Path(folder)
        self.sock, self._token = socket_path, token
        self.member, self.roles = member or None, list(roles)
        self.session_id = session_id
        self.clock, self.send = clock, send
        self.key = socket_key(socket_path)
        self.current = session_id  # the window's session now (``hand_over``)
        self.names = {member.lower()} if member else set()
        self.config = self.root / ".weside" / "config.json"
        self.block: dict = {"routes": {}}
        self.mtime: float | None = None
        (self.dir / "tails").mkdir(parents=True, exist_ok=True)
        (self.dir / "presence").mkdir(parents=True, exist_ok=True)
        self.state_file = self.dir / "tails" / f"{self.key}.json"
        self.state = ep.read_json(self.state_file, None)
        if not isinstance(self.state, dict):
            # a new tail starts at the newest row: what came before was addressed to others
            rows = ep.read_rows(self.dir / "events.jsonl")
            self.state = {"cursor": max((int(r.get("seq") or 0) for r in rows), default=0)}

    # --- presence ---------------------------------------------------------------------------

    def parked(self) -> bool:
        try:
            board = json.loads(crew_mod.resolve_board(self.root).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        lines = (
            [x for x in (board.get("sessions") or []) if isinstance(x, dict)]
            if isinstance(board, dict)
            else []
        )
        # this session's line by its id; else (a line the coordinator wrote without an id, an id
        # that changed with /clear) by the member's slug or name
        hit = next(
            (
                x
                for sid in (self.current, self.session_id)
                if sid
                for x in lines
                if x.get("session_id") == sid
            ),
            None,
        )
        if hit is None:
            hit = next(
                (x for x in lines if str(x.get("name") or "").strip().lower() in self.names), None
            )
        return bool(hit) and hit.get("state") == "parked"

    def presence_path(self) -> Path:
        return self.dir / "presence" / f"{self.key}.json"

    def write_presence(self) -> None:
        doc = {
            "name": self.key,
            "member": self.member,
            "session_id": self.session_id,
            "roles": self.roles,
            "parked": self.parked(),
            "heartbeat": self.clock(),
        }
        if self.current != self.session_id:
            doc["current_session"] = self.current
        ep.write_json(self.presence_path(), doc)

    def leave(self) -> None:
        with contextlib.suppress(OSError):
            self.presence_path().unlink()

    # --- one cycle ----------------------------------------------------------------------------

    def reload(self) -> None:
        try:
            mtime = self.config.stat().st_mtime
        except OSError:
            return
        if mtime == self.mtime:
            return
        self.mtime = mtime
        _, crew = ep.load_crew(self.root)
        if self.member:
            entry = (crew.get("members") or {}).get(self.member) or {}
            self.names = {
                self.member.lower(),
                str(entry.get("name") or self.member).strip().lower(),
            }
        with contextlib.suppress(routes_mod.EventsError):
            self.block = routes_mod.validate(
                ep.read_block(self.config), crew
            )  # invalid: keep the last

    def routed(self, row: dict, as_roles: list[str]) -> bool:
        allowed = set(routes_mod.targets(self.block, row.get("kind", ""), row.get("fields") or {}))
        if row.get("damage"):
            allowed.add("coordinator")
        if row.get("escalated") and row.get("kind") in ep.SELF_SKIP_KINDS:
            allowed |= {"coordinator", "machinery"}  # an open prompt nobody else receives
        mine = set(self.roles) | {self.member} - {None}
        if routes_mod.is_repeat(row):  # addressed by session id, whoever the starter is
            return bool(allowed) and bool({"starter", "coordinator"} & set(as_roles))
        if self.member is None:  # epic_master reaches only a master's tail
            mine.add(routes_mod.EPIC_MASTER)
        return bool(allowed & mine & set(as_roles))

    def answered(self, row: dict, now: float) -> bool:
        """Whether the prompt a repeat names is no longer open, by the poller's last sample."""
        at = epoch(row.get("observed_at"))
        if at is None or now - at > REPEAT_KEEP_S:
            return True
        prompts = (ep.read_json(self.dir / "state.json", None) or {}).get("prompts") or {}
        episode = prompts.get((row.get("fields") or {}).get("sid")) or {}
        return row.get("object") != f"prompt:{event_id('prompt:' + str(episode.get('key')))}"

    def _send(self, text: str) -> None:
        try:
            self.send(self.sock, self._token, text)
        except OSError as exc:
            if isinstance(exc, (FileNotFoundError, ConnectionRefusedError)) or exc.errno in (
                errno.ENOENT,
                errno.ECONNREFUSED,
            ):
                raise SessionGoneError() from None
            raise

    def cycle(self) -> int:
        """One cycle; the number of lines delivered. ``SessionGoneError`` when the socket is gone."""
        if not os.path.exists(self.sock):
            raise SessionGoneError()
        self.reload()
        with contextlib.suppress(OSError, ValueError):
            handed = session_file(self.dir, self.key).read_text(encoding="utf-8").strip()
            if handed and handed != self.current:
                self.current, self.state["started"] = handed, self.clock()
                self.save()
        self.write_presence()
        now = self.clock()
        fold_s = int(self.block.get("fold_s", 600))
        cursor = int(self.state.get("cursor") or 0)
        fold = self.state.setdefault("fold", {})
        kept = self.state.setdefault("digest", [])
        sent = 0
        for row in ep.read_rows(self.dir / "events.jsonl"):
            seq = int(row.get("seq") or 0)
            if seq <= cursor:
                continue
            as_roles = [a.get("as") for a in row.get("to") or [] if a.get("session") == self.key]
            if as_roles:
                reason = self.handle(row, as_roles, now, fold, fold_s, kept)
                sent += reason == "delivered"
            cursor = seq
            self.state["cursor"] = cursor
            self.save()
        if kept and not self.state.get("last_digest"):
            self.state["last_digest"] = now  # the hour starts with the first kept line
        if kept and now - float(self.state.get("last_digest") or 0) >= DIGEST_S:
            self._send(routes_mod.digest(kept))
            self.state["digest"], self.state["last_digest"] = [], now
            sent += 1
            self.save()
        return sent

    def handle(
        self, row: dict, as_roles: list[str], now: float, fold: dict, fold_s: int, kept: list
    ) -> str:
        extra = {}
        line = routes_mod.render(row)
        fkey = f"{row.get('kind')}|{row.get('object')}"
        if row.get("kind") in (COMMAND, MESSAGE):
            reason = self.command(row, now)
            delivered = reason == "delivered"
            sid = (row.get("fields") or {}).get("session_id")
            extra = {"object": row.get("object"), "session_id": sid}
        elif not self.routed(row, as_roles):
            reason, delivered = "not routed", False
        elif routes_mod.is_repeat(row) and self.answered(row, now):
            reason, delivered = "answered", False
        elif now - float(fold.get(fkey) or 0) < fold_s:
            reason, delivered = "folded", False
        elif not routes_mod.is_repeat(row) and (
            routes_mod.mode(self.block, row.get("kind", ""), row.get("fields") or {}) == "digest"
        ):
            kept.append(line)
            reason, delivered = "digest", False
        else:
            self._send(line)
            fold[fkey] = now
            if len(fold) > FOLD_KEEP:
                for k in sorted(fold, key=fold.get)[: len(fold) - FOLD_KEEP]:
                    del fold[k]
            reason, delivered = "delivered", True
        ep.append_rows(
            self.dir / "ledger.jsonl",
            [
                {
                    "id": row.get("id"),
                    "to": self.key,
                    "delivered": delivered,
                    "delivered_at": iso(now),
                    "reason": reason,
                    "source_at": row.get("source_at"),
                    **extra,
                }
            ],
        )
        if reason == "gone":
            raise SessionGoneError()
        return reason

    def command(self, row: dict, now: float) -> str:  # noqa: PLR0911
        """Deliver a command's or a message's line or say why not. Marked as taken first: a line that is lost shows
        as not delivered, one that came twice would run twice."""
        f = row.get("fields") or {}
        text = routes_mod.order_line(row)
        mark = f"{row.get('object')}|{self.current}"
        taken = self.state.setdefault("commands", [])
        sent, latest = epoch(row.get("observed_at")), epoch(f.get("latest"))
        if f.get("session_id") != self.current:
            return "other session"  # socket names come back with another process
        if text is None:
            return "unreadable"
        if mark in taken:
            return "repeated"
        if sent is None or latest is None or not sent - ep.CLOCK_SLACK_S <= now <= latest:
            return "lapsed"
        taken.append(mark)
        del taken[:-FOLD_KEEP]
        self.save()
        try:
            self._send(text)
        except BlockingIOError:  # refused at the connect, so nothing went out: the next cycle
            taken.remove(mark)
            self.save()
            raise
        except SessionGoneError:
            return "gone"
        except OSError:
            return "not delivered"
        return "delivered"

    def save(self) -> None:
        ep.write_json(self.state_file, self.state)

    def run(self, cycles: int | None = None, moved: Callable[[], bool] = lambda: False) -> str:
        n = 0
        self.state["started"] = self.clock()
        with contextlib.suppress(OSError):
            self.save()
        try:
            while True:
                try:
                    self.cycle()
                except SessionGoneError:
                    raise
                except OSError:
                    pass  # a socket hiccup: the cursor stays, the next cycle tries again
                n += 1
                if cycles is not None and n >= cycles:
                    return "cycles"
                time.sleep(CYCLE_S)
                if moved():
                    self.leave()
                    return "moved"
        except SessionGoneError:
            self.leave()
            return "gone"


def is_master(environ: dict) -> bool:
    """A master session without a companion: ``WE_ROLE=master`` and no ``WESIDE_COMPANION``."""
    return (
        str(environ.get("WE_ROLE") or "").strip() == "master"
        and not str(environ.get("WESIDE_COMPANION") or "").strip()
    )


def member_and_roles(root: Path, environ: dict) -> tuple[str | None, list[str]]:
    """The crew member this session is (its pin) and every role key bound to it."""
    pin = str(environ.get("WESIDE_COMPANION") or "").strip()
    if not pin or str(environ.get("WE_ROLE") or "").strip() == "worker":
        return None, []
    _, crew = ep.load_crew(root)
    found = crew_mod.member(crew, pin) if crew else None
    if not found:
        return None, []
    slug = found[0]
    roles = sorted(k for k, v in (crew.get("roles") or {}).items() if v == slug)
    return slug, roles


def take_lock(folder: Path, key: str) -> int | None:
    (folder / "tails").mkdir(parents=True, exist_ok=True)
    fd = os.open(str(folder / "tails" / f"{key}.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def session_file(folder: Path, key: str) -> Path:
    return folder / "tails" / f"{key}.session"


def hand_over(root: Path, environ: dict[str, Any], source: Any) -> None:
    """Leave the window's session id for its running tail (the start hook, by its ``source``). A
    ``startup`` clears what an earlier window left, since socket names come back; it hands nothing
    over, for a ``claude -p`` started inside a session may carry that session's socket. A compaction
    keeps the id."""
    sock, sid = environ.get("CLAUDE_CODE_MESSAGING_SOCKET"), environ.get("CLAUDE_CODE_SESSION_ID")
    if not sock or not sid or not (member_and_roles(root, environ)[0] or is_master(environ)):
        return
    path = session_file(ep.events_dir(root, environ), socket_key(sock))
    with contextlib.suppress(OSError):
        if source in (None, "startup"):
            path.unlink()
        if source in (None, "startup", "compact"):
            return
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(sid, encoding="utf-8")
        os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--root", required=True)
    r.add_argument("--cycles", type=int)
    a = ap.parse_args(argv)
    token = os.environ.pop("CLAUDE_CODE_MESSAGING_TOKEN", "")
    sock = os.environ.get("CLAUDE_CODE_MESSAGING_SOCKET", "")
    root = Path(a.root)
    member, roles = member_and_roles(root, dict(os.environ))
    if fcntl is None or not sock or not token or not (member or is_master(os.environ)):
        return 2
    session_id, current = os.environ.get("CLAUDE_CODE_SESSION_ID", ""), None
    while True:
        folder = ep.events_dir(root)
        fd = take_lock(folder, socket_key(sock))
        if fd is None:
            return 0
        tail = Tail(root, folder, sock, token, member, roles, session_id=session_id)
        tail.current = current or tail.current
        end = tail.run(a.cycles, functools.partial(ep.moved, root, folder))
        os.close(fd)
        if end != "moved":
            return 0
        current = tail.current


def spawn(root: Path, environ: dict[str, Any]) -> str:
    """Start this session's tail detached; the token travels in its environment only."""
    import subprocess  # noqa: PLC0415

    member, _ = member_and_roles(root, environ)
    if not member and not is_master(environ):
        return "events: no tail (this session is no crew member and no master)"
    if not environ.get("CLAUDE_CODE_MESSAGING_SOCKET") or not environ.get(
        "CLAUDE_CODE_MESSAGING_TOKEN"
    ):
        return "events: no tail (this Claude Code has no inbox socket)"
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "run", "--root", str(root)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
        env=dict(environ),
    )
    return f"events: tail {proc.pid} for {member or 'master'}"


if __name__ == "__main__":
    sys.exit(main())
