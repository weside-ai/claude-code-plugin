#!/usr/bin/env python3
"""The owner's answers, load targets and commands from weside, applied on this machine: the only way
from outside into it.

The carrier of the `weside` CLI lays each entry of a circle down as a file and takes a result back
(docs/board.md § The crew in weside: the files, the entry `answer`, the results). The collector's loop
(`crew_document.py loop`) calls `Applier.turn` every two seconds; under its lock, so one process per
machine applies. This file decides whether an entry may be read as an answer and which question it
means. Whether the answer takes effect is `hooks/board/answer.py` `apply`'s, as for a click.
A `load_target` entry is read here as strictly; order and file are `load_target.py`'s. A `command` is
`crew_commands.py`'s from its fields to its result, and so are a `message` and a
  `state_request`; a `wish` is `crew_wishes.py`'s.
Here they are only found and their results laid down.

- **Read strictly.** Every name in the file is known and every value is one of the contract's, or the
  entry ends as `refused` with a `detail` and changes nothing. An unknown name could carry a condition this
  version does not see. The log names the field or the kind, never a content.
- **Not ours, not touched.** An entry under another `document_id` (the board moved), one in `stopped/`
  and one whose file names no machine get no result: the carrier decides about them. A file nested too
  deeply to be read is `refused` although nobody can tell whose it is.
- **The question is found by its key**, computed over the question log, never by its number: numbers
  start again with an empty state directory. Only a question the document of the entry's own circle
  holds counts: a mistake in weside must not carry an answer into another circle, or to a question
  that never left the machine. An entry already in the answer log is not asked again.
- **At least once in, once applied.** The answer line is effect and record in one, and it holds the
  entry's id: an entry seen again, after a crash between line and result too, gives its first
  result. A result is written only while its entry is there.
- **No result yet** while the board, its question log or the circle's document is away or unreadable,
  while the change request's head cannot be read, or while a go that must stand on
  the change request is not posted: tried again after a minute, a failed go comment after 1, 2, 4 …
  minutes, since each try leaves a line in the question log. After `GO_TRIES`, about an hour, the result
  goes out without it: the answer took effect at the first try, and a change request that is gone would
  hide that for good. The CI job then still waits for the go, which `board.py answer` posts again.
- **`gh` holds nobody up.** A turn ends after the first entry that asked `gh`, which may hang for a
  minute, so the documents keep going out; entries not tried yet come before those that wait.
- **One bad entry stops no other.** What fails on this machine (a lock, a disk) is tried again in a
  minute; it is never the entry's fault and gives no result.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / "hooks" / "board"))
import answer as answerlib  # noqa: E402
import board as boardlib  # noqa: E402
import crew_commands  # noqa: E402
import crew_document as cd  # noqa: E402
import crew_wishes  # noqa: E402
import load_target  # noqa: E402

FOLDER = re.compile(r"[1-9]\d*\.entries")
ENTRY = re.compile(r"([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\.json")
# what the carrier adds, the envelope every entry has, and the kind's own fields
ENVELOPE = {
    *("document_id", "moved_at"),
    *("entry_id", "kind", "target", "text", "author", "created_at", "expires_at"),
}
FIELDS = ENVELOPE | {"answer", "client_answer_id", "answered_from"}
TARGET_FIELDS = ENVELOPE | {"percent", "client_entry_id", "age_ms"}
KIND = "answer"
ANSWERS = ("accept", "deny", "followup", "update")
ANSWERED_FROM = ("app", "cli", "companion")  # the last: the owner told it, it passes the words on
TEXT_CHARS = 4000
RETRY_S, GO_TRIES = 60, 7
AGE_MS_MAX = 10**15  # beyond any age; a larger number fits no float
# `apply`'s outcomes as the contract's (result, detail); the others give no result yet
RESULTS = {
    "applied": ("applied", None),
    "already_merged": ("applied", "already_merged"),
    "stale_head": ("stale_head", None),  # only for an entry an older log answered so
    "closed": ("superseded", None),
    "unknown": ("refused", "question_unknown"),
}


class RefusedError(Exception):
    """An entry that is no answer; the message names a field or a kind, never a content."""

    detail = "unreadable"


def _named(name) -> str:
    """A name from outside for the log: short, printable, quoted."""
    return ascii(str(name)[:40])


class AwayError(Exception):
    """What an entry needs here cannot be read right now; it says nothing about the entry."""


def _writable(text: str) -> bool:
    """Whether the answer log can hold it: a lone surrogate has no UTF-8."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def read_entry(entry: dict, entry_id: str) -> dict:
    """The entry's answer, or `RefusedError`."""
    kind = entry.get("kind")
    if not isinstance(kind, str):
        raise RefusedError(f"kind is a {type(kind).__name__}")
    if kind != KIND:
        raise RefusedError(f"kind {_named(kind)} is not known")
    unknown = sorted(set(entry) - FIELDS)
    if unknown:
        raise RefusedError(f"field {_named(unknown[0])} is not known")
    target, text = entry.get("target"), entry.get("text")
    fits = {
        "entry_id": entry.get("entry_id") == entry_id,
        "target": isinstance(target, dict)
        and set(target) == {"kind", "key"}
        and target["kind"] == "question"
        and isinstance(target["key"], str)
        and bool(target["key"]),
        "answer": entry.get("answer") in ANSWERS,
        "answered_from": entry.get("answered_from") in ANSWERED_FROM,
        "client_answer_id": isinstance(entry.get("client_answer_id"), str),
        "text": text is None
        or (isinstance(text, str) and len(text) <= TEXT_CHARS and _writable(text)),
        "created_at": cd.stamp(entry.get("created_at")) is not None,
        "expires_at": entry.get("expires_at") is None,  # an answer counts a day late too
    }
    wrong = [name for name, ok in fits.items() if not ok]
    if wrong:
        raise RefusedError(f"field {wrong[0]} has no value of the contract")
    return entry


def read_target(entry: dict, entry_id: str) -> datetime:
    """The `created_at` of a `load_target` entry that fits the contract, or `RefusedError`."""
    unknown = sorted(set(entry) - TARGET_FIELDS)
    if unknown:
        raise RefusedError(f"field {_named(unknown[0])} is not known")
    created = cd.fi.parse_ts(entry.get("created_at"))
    fits = {
        "entry_id": entry.get("entry_id") == entry_id,
        "target": entry.get("target") is None,
        "text": entry.get("text") is None,
        "percent": load_target.whole(entry.get("percent"), 100),
        "client_entry_id": isinstance(entry.get("client_entry_id"), str),
        "age_ms": load_target.whole(entry.get("age_ms"), AGE_MS_MAX),
        "created_at": created is not None,
        "expires_at": entry.get("expires_at") is None,
    }
    wrong = [name for name, ok in fits.items() if not ok]
    if wrong:
        raise RefusedError(f"field {wrong[0]} has no value of the contract")
    return created


def carried(circle_document: Path) -> int | None:
    """The target the circle's document on disk carries."""
    try:
        doc = json.loads(circle_document.read_text(encoding="utf-8"))
        return doc["load"]["target_percent"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def in_circle(file: Path, key: str) -> bool:
    """Whether the document of the entry's circle, `<circle>.json` beside its folder, has the question."""
    path = file.parent.with_name(f"{file.parent.name.split('.')[0]}.json")
    try:
        items = json.loads(path.read_text(encoding="utf-8"))["items"]
        return any(i["kind"] == "question" and i["key"] == key for i in items)
    except (OSError, ValueError, KeyError, TypeError):
        raise AwayError(f"{path.name} is not read") from None


def find_question(state, key: str) -> tuple:
    """(number, key as the log gives it) of the question weside calls `key`, else (None, None)."""
    if not state.board_path.is_file():
        raise AwayError("the board is not there")
    for qid, asked, q in cd.asked_questions(state.questions(), state.board()):
        raw = cd.question_key(qid, asked, q)
        if cd.item_key(raw) == key:
            return qid, raw
    if not state.log_path("questions").is_file():
        raise AwayError("the question log is not there")
    return None, None


class Applier:
    """The entries of every circle in `folder`; its memory is only when to try one again."""

    def __init__(
        self,
        folder: Path,
        log,
        run=None,
        clock=time.monotonic,
        home=lambda: None,
        takes=lambda: None,
        commands: crew_commands.Commands | None = None,
        wishes: crew_wishes.Wishes | None = None,
    ):
        self.folder, self.log, self.run, self.clock = folder, log, run, clock
        self.home = (
            home  # the circle of the crew's own repo, None: it names none; raises: not read
        )
        self.takes = takes  # `crew_document.takes_target`: True, False, None for not told
        self.commands = commands  # None: a command is a kind nobody here knows
        self.wishes = wishes  # None: so is a wish
        self.later: dict = {}  # entry id → not before
        self.go_tries: dict = {}  # entry id → how often its go comment failed
        self.asked_gh = False

    def waiting(self) -> list:
        """The entry files without a result."""
        out = []
        for folder in self.folder.glob("*.entries"):
            if not FOLDER.fullmatch(folder.name):
                continue
            with contextlib.suppress(OSError):
                names = set(os.listdir(folder))
                ids = [m.group(1) for m in map(ENTRY.fullmatch, names) if m]
                out += [folder / f"{i}.json" for i in ids if f"{i}.result.json" not in names]
        return out

    def turn(self, board: Path) -> None:
        """The entries that are due, those not tried yet first, then the oldest; up to the first that
        asked `gh`."""
        files = self.waiting()
        ids = {f.stem for f in files}
        self.later = {k: v for k, v in self.later.items() if k in ids}
        self.go_tries = {k: v for k, v in self.go_tries.items() if k in ids}
        due = [f for f in files if self.later.get(f.stem, 0) <= self.clock()]
        if not due and not self.commands:
            return
        try:
            machine = cd.document_id()
        except Exception as exc:  # the documents' run names it as well
            self.log(f"entries: {exc}")
            return
        if self.commands:
            self.commands.watch(machine)
        if self.wishes:
            try:
                self.wishes.watch(board)
            except Exception as exc:  # a broken crew file, a disk: looked at again
                self.log(f"wishes: {type(exc).__name__}")
        read = [(f, self.read(f)) for f in due]
        mine = [(f, e) for f, e in read if e is not None and e["document_id"] == machine]
        self.asked_gh = False
        for file, entry in sorted(mine, key=self.rank):
            if self.asked_gh:
                break
            try:
                self.one(boardlib.StateDir(board), file, entry)
            except AwayError as exc:
                self.log(f"entry {file.stem}: waits, {exc}")
                self.wait(file.stem, RETRY_S)
            except Exception as exc:  # this machine's fault, not the entry's: again in a minute
                self.log(f"entry {file.stem}: not applied yet ({type(exc).__name__})")
                self.wait(file.stem, RETRY_S)

    def rank(self, found: tuple) -> tuple:
        file, entry = found
        created = entry.get("created_at")
        return self.later.get(file.stem, 0), created if isinstance(created, str) else "", file.stem

    def gh(self, *args, **kwargs):
        self.asked_gh = True
        return (self.run or subprocess.run)(*args, **kwargs)

    def read(self, file: Path) -> dict | None:
        """The file's object; None for one that names no machine, which nobody can call ours."""
        try:
            entry = json.loads(file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None  # finished or stopped since the folder was listed
        except (
            RecursionError
        ):  # whose it is cannot be read either; a foreign one's result is never sent
            self.log(f"entry {file.stem}: refused, nested too deeply")
            self.lay(file, "refused", RefusedError.detail)
            return None
        except (OSError, ValueError):
            entry = None
        if isinstance(entry, dict) and isinstance(entry.get("document_id"), str):
            return entry
        self.log(f"entry {file.stem}: the file names no machine; left alone")
        return None

    def target(self, file: Path, entry: dict) -> None:
        """A `load_target` entry. `applied` only once the circle's document on disk carries the
        target the file holds now, whoever set it: weside would else show it beside the old one."""
        home, circle = self.home(), int(file.parent.name.split(".")[0])
        if circle != home:  # without a result it would come back for good
            self.log(f"entry {file.stem}: refused, a target for another circle")
            self.lay(file, "refused", None)
            return
        try:
            created = read_target(entry, file.stem)
        except RefusedError as exc:
            self.log(f"entry {file.stem}: refused, {exc}")
            self.lay(file, "refused", exc.detail)
            return
        takes = self.takes()
        if takes is None:
            raise AwayError("whether the crew takes a target is not told yet")
        if not takes:  # no `applied` could ever follow
            written = (load_target.read() or {}).get("entry_id") == file.stem
            if not written:
                self.log(f"entry {file.stem}: refused, the crew takes no target")
            self.lay(file, "applied" if written else "refused", None)
            return
        tap = file.stat().st_mtime - entry["age_ms"] / 1000
        if load_target.apply(file.stem, circle, entry["percent"], created, tap) == "superseded":
            self.lay(file, "superseded", None)
        elif carried(file.parent.with_name(f"{circle}.json")) == load_target.target():
            self.lay(file, "applied", None)

    def taker(self, kind, state):
        """Who carries an entry of this kind out and says its result, None for an answer."""
        if kind in (crew_commands.KIND, crew_commands.STATE_REQUEST) and self.commands:
            return self.commands.take
        if kind == crew_commands.MESSAGE and self.commands:
            return self.commands.messages.take
        if kind == crew_wishes.KIND and self.wishes:
            return lambda file, entry: self.wishes.take(file, entry, state.board_path, self.home())
        return None

    def one(self, state, file: Path, entry: dict) -> None:
        if entry.get("kind") == load_target.KIND:
            self.target(file, entry)
            return
        take = self.taker(entry.get("kind"), state)
        if take:
            got = take(file, entry)
            if got:
                self.lay(file, *got)
            return
        try:
            asked = read_entry(entry, file.stem)
        except RefusedError as exc:
            self.log(f"entry {file.stem}: refused, {exc}")
            self.lay(file, "refused", exc.detail)
            return
        target = asked["target"]["key"]
        done = next((a for a in state.answers() if a.get("entry_id") == file.stem), None)
        if done:  # it took effect: its first result, whatever the document holds by now
            qid, key = done["id"], None
        else:
            qid, key = find_question(state, target) if in_circle(file, target) else (None, None)
        if qid is None:
            self.log(f"entry {file.stem}: refused, its question is not known here")
            self.lay(file, *RESULTS["unknown"])
            return
        author = asked.get("author")
        got = answerlib.apply(
            state,
            qid,
            asked["answer"],
            None,
            via="weside",
            quote=asked["text"],
            key=key,
            entry_id=file.stem,
            answered_at=cd.stamp(asked["created_at"]),
            run=self.gh,
            answered_from=asked["answered_from"],
            through=author.get("through") if isinstance(author, dict) else None,
        )
        if got["outcome"] not in RESULTS:
            self.log(f"entry {file.stem}: {qid} waits, the head of its change request is not read")
            self.wait(file.stem, RETRY_S)
            return
        go = got.get("go")
        if go and not go[0]:
            tries = self.go_tries[file.stem] = self.go_tries.get(file.stem, 0) + 1
            if tries < GO_TRIES:
                self.log(f"entry {file.stem}: {qid} is applied, its go comment is not posted yet")
                self.wait(file.stem, RETRY_S * 2 ** (tries - 1))
                return
            self.log(f"entry {file.stem}: {qid} is applied, its go comment could not be posted")
        self.lay(file, *RESULTS[got["outcome"]], at=(got.get("line") or {}).get("ts"))

    def wait(self, entry_id: str, seconds: int) -> None:
        self.later[entry_id] = self.clock() + seconds

    def lay(
        self,
        file: Path,
        result: str,
        detail: str | None,
        at: str | None = None,
        state: str | None = None,
    ) -> None:
        """The result beside its entry, whole and mode 600; none for an entry a move took away."""
        if not file.exists():
            return
        at = cd.stamp(at) or cd.iso(datetime.now(timezone.utc))
        fd, tmp = tempfile.mkstemp(prefix=f".{file.stem}.", suffix=".tmp", dir=str(file.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                said = {"result": result, "at": at, "detail": detail}
                json.dump({**said, "detail_state": state} if state else said, fh)
            os.replace(tmp, file.with_name(f"{file.stem}.result.json"))
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
