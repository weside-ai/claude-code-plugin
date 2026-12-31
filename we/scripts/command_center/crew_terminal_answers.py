#!/usr/bin/env python3
"""What the companions entered in weside, as the terminal shows it, and the owner's answer to a
companion's question given there (the files: `we/docs/board.md` § The crew in weside).

  crew_terminal_answers.py view --crew FILE                      the document `view` returns
  crew_terminal_answers.py answer W12 KIND [--seen T] --crew FILE  one answer (the /board pane)

The Zentrale, `board.py` and the /board pane take every text from here, so there is one filter:
`_filtered` drops control characters, escape sequences and invisible characters from each string of
the carrier's files before anything reads it, and a companion's name goes through `companion_name`
on top, as it stands inside sentences of ours. Nothing here writes to a session.

An answer is one file `<circle id>.answers/<answer id>.json`, written whole and once: a lock and the
answers that still lie there keep a second press of the same question from becoming a second answer.
A yes or no names the version of the question that was on the screen (`seen`); one given to an older
version than the board now has is not written. The carrier sends it, or lays an outcome beside it and
discards it. `sentences` turns answers, outcomes and the carrier's `reachable` into words; it reads
them anew each time, so a refusal that comes hours later stands there also in a pane opened after it.
Only the carrier deletes these files, and an answer cannot be taken back.

Exits of the command line: 0 written, or the same answer already waits; 4 with a note on stderr,
which the pane shows, when the answer was not taken; 1 nothing written.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import crew as crew_mod  # noqa: E402
import crew_circle  # noqa: E402


def _answer_module():
    path = HERE.parent.parent / "hooks" / "board" / "answer.py"
    spec = importlib.util.spec_from_file_location("we_board_answer", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_answers = _answer_module()
clean, companion_name = _answers.clean, _answers.companion_name

SCHEMA_VERSION = 1
WESIDE = "weside"
TEXT_CHARS = 4000  # weside's limit for the owner's words
KINDS = {
    "accept": "accepted",
    "deny": "denied",
    "followup": "follow-up asked",
    "update": "update asked",
}
CLOSING = ("accept", "deny")
ANSWER_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
NOBODY = "your companion"  # in a sentence, for a name of which no letter is left
# A work item's states, as the app names its columns.
COLUMNS = {
    "backlog": "Backlog",
    "selected": "Ready",
    "in_progress": "In progress",
    "in_review": "In review",
    "in_test": "In test",
    "done": "Done",
    "on_hold": "Parked",
}
CHANGED = (
    "{number}: your answer doesn't count yet, {name} has added to the question. "
    "Read it again, then answer."
)
UNREACHABLE = (
    "{number}: weside can't be reached. Your answer is saved and will be sent later by itself."
)
IN_THE_APP = "{number}: your answer from the app counts. The one saved here wasn't used."
WITHDRAWN = (
    "{number}: {name} has withdrawn the question. Your saved answer wasn't used, "
    "and there's nothing you need to do."
)
SIGN_IN = (
    "{number}: your answer didn't arrive, weside is rejecting this computer's sign-in. "
    "Answer the question in the app."
)
SIGN_IN_AGAIN = "Sign in again: `weside auth login`"  # a second factor would refuse it again
NOT_ARRIVED = (
    "{number}: your answer didn't arrive. Check in the app whether the question is still open."
)
WAITING = (
    "{number}: your earlier answer ({kind}) is already waiting to be sent. This one wasn't saved."
)


# Why a companion's wish to move a work item came to nothing, by weside's closed list.
DECLINED = {
    "role_may_not": "{name} may not do this in this crew.",
    "author_unknown": "the computer can't match {name} to a crew member.",
    "unknown_item": "the ticketing system can't find this story.",
    "trigger_missing": "it doesn't say what will wake the story again.",
    "epic_missing": "the story belongs to no epic.",
    "epic_not_approved": "the epic isn't approved yet.",
    "not_on_the_line": "the story isn't in its epic's approved scope.",
    "plan_missing": "the plan is still missing.",
    "plan_not_ready": "the plan isn't ready yet.",
    "risk_unknown": "the risk hasn't been rated yet.",
    "review_missing": "a review of the plan is still missing.",
    "other_owner": "someone else in the crew has to take this step.",
    "not_possible_there": "the ticketing system doesn't offer this step here.",
    "unreadable": "the computer couldn't read the request.",
}
ENDED = {
    "expired": "Expired: the computer couldn't carry out the request for 7 days.",
    "not_arrived": "Not delivered: the crew's computer was changed.",
}
WISHED = {"park": "on_hold", "wake": "backlog", "select": "selected", "to_backlog": "backlog"}


class Place(NamedTuple):
    """Where plugin and carrier keep a circle's files."""

    folder: Path
    circle: int

    @property
    def board(self) -> Path:
        return self.folder / f"{self.circle}.weside.json"

    @property
    def answers(self) -> Path:
        return self.folder / f"{self.circle}.answers"


class NotTakenError(Exception):
    """The answer was not written; the message says why, `code` which case it is."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def place_of(crew_path, crew, cwd: Path) -> Place | None:
    """None without a circle, and where it cannot be read."""
    try:
        circle = crew_circle.circle_of(crew_path.parent.parent if crew_path else cwd)
        state = crew_mod.state_dir(crew_path, crew if crew_path else None)
    except (crew_circle.CircleUnreadableError, crew_mod.CrewError):
        return None
    return None if circle is None else Place(crew_circle.folder(state), circle)


# --- reading ----------------------------------------------------------------------------------


def _filtered(value):
    """A value of the carrier's files with every string, keys included, through the one filter."""
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, list):
        return [_filtered(v) for v in value]
    if isinstance(value, dict):
        return {clean(k): _filtered(v) for k, v in value.items()}
    return value


def _line(value) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _words(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _name(value) -> str:
    return companion_name(value) or NOBODY


def _instant(value) -> datetime | None:
    """A moment to the microsecond; Python 3.9 reads no other fraction than 3 or 6 digits."""
    if not isinstance(value, str):
        return None
    found = re.fullmatch(
        r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:\d\d)", value.strip()
    )
    if not found:
        return None
    fraction, zone = (found[2] or "").ljust(6, "0")[:6], found[3].replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(f"{found[1]}.{fraction}{zone}").astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _same_version(a, b) -> bool:
    return bool(a) and (a == b or (_instant(a) is not None and _instant(a) == _instant(b)))


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


class _Board(NamedTuple):
    read: bool
    unreachable: bool
    items: list


SHOWN = ("question", "note", "own_state", "column_order", "mark")
BESIDE = ("work_item", "session")  # they name what an entry is about


def _board(place: Place) -> _Board:
    """The entries of the carrier's file, filtered; a row of another shape is left out."""
    data = _json(place.board)
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return _Board(False, False, [])
    reason = data.get("reason")
    # another account is signed in: the head of the Zentrale says so, and that is not an outage
    other = isinstance(reason, dict) and reason.get("code") == "other_account"
    state = data.get("state")
    items = state.get("items") if isinstance(state, dict) else None
    kept = [
        {**i, "text": i["text"] if isinstance(i.get("text"), dict) else {}}
        for i in (items if isinstance(items, list) else [])
        if isinstance(i, dict)
        and isinstance(i.get("facts"), dict)
        and isinstance(i.get("key"), str)
        and (i.get("kind") in BESIDE or (i.get("kind") in SHOWN and i.get("origin") == WESIDE))
    ]
    return _Board(True, data.get("reachable") is False and not other, _filtered(kept))


def _of(items: list, kind: str) -> list:
    return [i for i in items if i["kind"] == kind]


def _given(place: Place) -> tuple:
    """(answers that wait to be sent, outcomes), both lists of dicts. An answer with an outcome
    beside it is over, also when the outcome cannot be read."""
    try:
        names = sorted(os.listdir(place.answers))
    except OSError:
        return [], []
    lying, ends, over = {}, [], set()
    for name in names:
        stem = name[: -len(".json")] if name.endswith(".json") else ""
        ident = stem[: -len(".outcome")] if stem.endswith(".outcome") else stem
        if not ANSWER_ID.fullmatch(ident):
            continue
        data = _filtered(_json(place.answers / name))
        if stem != ident:
            over.add(ident)
            if isinstance(data, dict) and isinstance(data.get("question_key"), str):
                ends.append(data)
        elif (
            isinstance(data, dict)
            and data.get("kind") in KINDS
            and _instant(data.get("answered_at"))
        ):
            lying[ident] = data
    return [lying[i] for i in sorted(lying) if i not in over], ends


# --- the sentences ----------------------------------------------------------------------------


def _sentence(end: dict) -> str | None:
    outcome, reason = end.get("outcome"), end.get("reason")
    if outcome == "changed":
        return CHANGED
    if outcome == "withdrawn":
        return WITHDRAWN
    if outcome == "superseded":  # by one from elsewhere: the board shows it
        return IN_THE_APP if end.get("answered_from") == "app" else None
    if outcome != "refused":
        return None
    if reason == "signed_out":
        return f"{SIGN_IN} {SIGN_IN_AGAIN}"
    return SIGN_IN if reason == "second_factor" else NOT_ARRIVED


def sentences(lying: list, ends: list, unreachable: bool) -> dict:
    """question key → the sentences that stand there now, the oldest first. An answer given after an
    outcome hides it here until the carrier deletes it, which it does before it sends that answer."""
    found = []
    for end in ends:
        at = _instant(end.get("at"))
        later = (a for a in lying if a.get("question_key") == end["question_key"])
        if at and any(_instant(a["answered_at"]) > at for a in later):
            continue  # answered again since
        found.append((at, end, _sentence(end)))
    if unreachable:
        found += [(_instant(a["answered_at"]), a, UNREACHABLE) for a in lying]
    first = datetime.min.replace(tzinfo=timezone.utc)
    out: dict = {}
    for _at, about, sentence in sorted(found, key=lambda f: f[0] or first):
        if sentence:
            number = _line(about.get("question_id")) or "?"
            said = sentence.format(number=number, name=_name(about.get("companion_name")))
            here = out.setdefault(str(about.get("question_key")), [])
            if said not in here:
                here.append(said)
    return out


def _beside(notices: list, number: str) -> list:
    """The sentences as they stand at their question: its own line already begins with the number."""
    short = [n[len(number) + 2 :] if n.startswith(f"{number}: ") else n for n in notices]
    return [f"Y{n[1:]}" if n.startswith("your ") else n for n in short]


# --- the document -----------------------------------------------------------------------------


def _when(value, now: datetime) -> str:
    at = _instant(value)
    if at is None:
        return ""
    return f"today {at:%H:%M} UTC" if at.date() == now.date() else f"{at:%d %b %H:%M} UTC"


def _joined(*parts) -> str:
    return " · ".join(p for p in parts if p)


def _question(item: dict, items: list, lying: list, now: datetime) -> dict:
    facts, text = item["facts"], item["text"]
    key = _line(facts.get("key"))
    about = next((w for w in _of(items, "work_item") if key and _line(w["key"]) == key), None)
    withheld = facts.get("title_withheld") is True or not about
    withheld = withheld or about["facts"].get("title_withheld") is True
    mine = [a for a in lying if a.get("question_key") == item["key"]]
    last = max(mine, key=lambda a: _instant(a["answered_at"]), default=None)
    at = _instant(last["answered_at"]) if last else None
    return {
        "id": _line(facts.get("question_id")),
        "question_key": item["key"],
        "state": _line(facts.get("state")),
        "by": f"{_name(facts.get('companion_name'))}, from weside",
        "urgent": facts.get("urgent") is True,
        "asked_at": facts.get("asked_at"),
        "when": _when(facts.get("asked_at"), now),
        "key": key or None,
        "key_title": None if withheld else _line(about["text"].get("title")) or None,
        "ask": _words(text.get("ask")),
        "recommendation": _words(text.get("recommendation")) or None,
        "written_at": item.get("written_at"),
        "given": f"✓ {KINDS[last['kind']]} {at:%H:%M} UTC" if last else None,
        "closed": any(a["kind"] in CLOSING for a in mine),
        "notices": [],
    }


def questions(items: list, lying: list, now: datetime) -> list:
    """Every question of a companion on the board, the open ones as they are drawn: urgent first,
    then the oldest."""
    first = datetime.min.replace(tzinfo=timezone.utc)
    found = [_question(i, items, lying, now) for i in _of(items, "question")]
    return sorted(found, key=lambda q: (not q["urgent"], _instant(q["asked_at"]) or first))


def _notes(items: list, now: datetime) -> list:
    names = {_line(s["key"]): _line(s["facts"].get("name")) for s in _of(items, "session")}
    found = []
    for item in _of(items, "note"):
        target = _line(item["facts"].get("target_key"))
        found.append(
            {
                "target": target,
                "about": names.get(target) or target,
                "by": f"Note from {_name(item['facts'].get('companion_name'))}",
                "written_at": item.get("written_at"),
                "when": _when(item.get("written_at"), now),
                "text": _words(item["text"].get("text")),
            }
        )
    first = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(found, key=lambda n: _instant(n["written_at"]) or first, reverse=True)


def notes_of(place: Place, target: str, now: datetime) -> list:
    """The notes at one session (its id) or work item (its key), the newest first."""
    return [n for n in _notes(_board(place).items, now) if n["target"] == _line(target)]


def _text_lines(text: str, indent: int, tone: str | None = None) -> list:
    return [
        {"text": line, "indent": indent, "tone": tone} for line in text.split("\n") if line.strip()
    ]


def _owner_lines(notices: list, shown: list) -> list:
    out = [line for n in notices for line in _text_lines(n, 0, "warning")]
    for q in shown:
        head = _joined(
            q["id"], q["by"], "urgent" if q["urgent"] else "", q["when"], q["key"], q["key_title"]
        )
        out += _text_lines(head, 0)
        out += [line for n in q["notices"] for line in _text_lines(n, 2, "warning")]
        out += _text_lines(q["ask"], 2)
        out += _text_lines(f"→ {q['recommendation']}" if q["recommendation"] else "", 2)
        out += _text_lines(q["given"] or "", 2)
    return out


def _why(wish: dict, name: str) -> str | None:
    """The sentence of a wish that came to nothing, None for any other."""
    if wish.get("result") != "refused":
        return ENDED.get(str(wish.get("result")))
    if wish.get("detail") == "moved_meanwhile":
        now = COLUMNS.get(str(wish.get("detail_state")))
        return f'Declined: it is now "{now}".' if now else "Declined: it is somewhere else now."
    why = DECLINED.get(str(wish.get("detail")))
    return f"Declined: {why.format(name=name)}" if why else "Declined."


def _wish_lines(items: list, now: datetime) -> list:
    """The wishes that came to nothing and that nobody has opened in weside, the oldest first."""
    first, found = datetime.min.replace(tzinfo=timezone.utc), []
    for item in _of(items, "work_item"):
        wish = item.get("wish")
        if not isinstance(wish, dict) or wish.get("seen_at"):
            continue
        author = wish.get("author")
        name = _name(author.get("through") if isinstance(author, dict) else None)
        why = _why(wish, name)
        if not why:
            continue
        way = [COLUMNS.get(str(s)) for s in (wish.get("from_state"), WISHED.get(wish.get("act")))]
        title = "" if item["facts"].get("title_withheld") is True else item["text"].get("title")
        when = _when(wish.get("result_at"), now)
        head = _joined(
            _line(item["key"]),
            f"{name}'s wish" + (f": {way[0]} → {way[1]}" if all(way) else ""),
            when,
            _line(title),
        )
        lines = [*_text_lines(head, 0), *_text_lines(why, 2, "warning")]
        found.append((_instant(wish.get("result_at")) or first, lines))
    return [line for _, lines in sorted(found, key=lambda f: f[0]) for line in lines]


def _entry_lines(items: list, now: datetime) -> list:
    """Notes, the companions' own states, the orders and the marks."""
    out = []
    for note in _notes(items, now):
        out += _text_lines(_joined(note["about"], note["by"], note["when"]), 0)
        out += _text_lines(note["text"], 2)
    for item in _of(items, "own_state"):
        on = item["facts"].get("waiting_on")
        waits = "Waiting for you" if on == "human" else on and f"Waiting for {_name(on)}"
        by = f"{_name(item['facts'].get('companion_name'))}, from weside"
        out += _text_lines(_joined(by, _when(item.get("written_at"), now), waits), 0)
        out += _text_lines(_words(item["text"].get("doing")), 2)
    for item in _of(items, "column_order"):
        keys = item["facts"].get("keys")
        keys = [_line(k) for k in keys if _line(k)] if isinstance(keys, list) else []
        if keys:
            column = COLUMNS.get(item["key"], _line(item["key"]))
            by = f"Order set by {_name(item['facts'].get('companion_name'))}"
            when = _when(item.get("written_at"), now)
            said = ", ".join(p for p in (by, when) if p)
            out += _text_lines(_joined(f"{column}: {', '.join(keys)}", said), 0)
    for item in _of(items, "mark"):
        if item["facts"].get("important") is True:
            by = f"Marked important by {_name(item['facts'].get('companion_name'))}"
            when = _when(item.get("written_at"), now)
            out += _text_lines(
                _joined(_line(item["key"]), ", ".join(p for p in (by, when) if p)), 0
            )
    return out


def view(place: Place, now: datetime) -> dict:
    """What the terminal shows: `questions` (the open ones, each with its `notices`), `notices` (the
    sentences about questions that are not open any more), the same as text lines (`owner`; after them the
    wishes to move a work item that came to nothing and that nobody has seen), the other
    `entries` as text lines, and `watch`, the paths whose change makes another read worthwhile."""
    lying, ends = _given(place)
    board = _board(place)
    said = sentences(lying, ends, board.unreachable)
    shown = [q for q in questions(board.items, lying, now) if q["state"] == "open"]
    for q in shown:
        q["notices"] = _beside(said.pop(q["question_key"], []), q["id"])
    notices = [n for here in said.values() for n in here]
    return {
        "watch": [str(place.board), str(place.answers)],
        "notices": notices,
        "questions": shown,
        "owner": [*_owner_lines(notices, shown), *_wish_lines(board.items, now)],
        "entries": _entry_lines(board.items, now),
    }


def told(place: Place, number: str) -> list:
    """The sentences about a question by its number, each with it: for a message that stands alone."""
    lying, ends = _given(place)
    keys = {
        str(a.get("question_key"))
        for a in [*lying, *ends]
        if _line(a.get("question_id")) == number
    }
    said = sentences(lying, ends, _board(place).unreachable)
    return [n for key in sorted(keys) for n in said.get(key, [])]


def question(place: Place, number: str, now: datetime) -> dict | None:
    """One question by its number, closed ones too, with its sentences; of one that left the board
    only these."""
    lying, ends = _given(place)
    board = _board(place)
    said = sentences(lying, ends, board.unreachable)
    found = [q for q in questions(board.items, lying, now) if q["id"] == number]
    if found:
        q = next((q for q in found if q["state"] == "open"), found[-1])
        return {**q, "notices": _beside(said.get(q["question_key"], []), number)}
    notices = _beside(told(place, number), number)
    return {"id": number, "state": "off the board", "notices": notices} if notices else None


# --- the answer -------------------------------------------------------------------------------


@contextlib.contextmanager
def _locked(place: Place):
    with (place.folder / f"{place.circle}.answers.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        yield


def _text_of(number: str, text: str | None) -> str | None:
    said = clean(text).strip()
    try:
        said.encode("utf-8")
    except UnicodeEncodeError:
        raise NotTakenError("text", f"{number}: the text is no valid UTF-8") from None
    if len(said) > TEXT_CHARS:
        raise NotTakenError("text", f"{number}: the text is longer than {TEXT_CHARS} characters")
    return said or None


def _sync_folder(path: Path) -> None:
    """A new name is on disk only with its folder."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(place: Place, answer: dict) -> None:
    if not place.answers.exists():
        place.answers.mkdir(mode=0o700, exist_ok=True)
        _sync_folder(place.folder)
    fd, temp = tempfile.mkstemp(prefix=".answer.", suffix=".tmp", dir=place.answers)  # mode 600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(answer, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, place.answers / f"{answer['client_answer_id']}.json")
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    with contextlib.suppress(OSError):  # the answer lies there and will be sent
        _sync_folder(place.answers)


def _asked(board: _Board, number: str) -> dict:
    """The open question with this number; raises `NotTakenError`."""
    if not board.read:
        raise NotTakenError("board", f"{number}: the board from weside can't be read")
    found = [i for i in _of(board.items, "question") if i["facts"].get("question_id") == number]
    if not found:
        raise NotTakenError("unknown", f"{number} is no question on the board from weside")
    item = next((i for i in found if i["facts"].get("state") == "open"), None)
    if item is None:
        raise NotTakenError("closed", f"{number} is already settled")
    return item


def _version(item: dict, number: str, kind: str, seen: str | None) -> str | None:
    """The version of the question this answer is for; raises `NotTakenError` for a yes or no to
    another one than the board has."""
    if kind not in CLOSING:
        return seen if _instant(seen) else None  # these two go through to any version
    if not seen:
        raise NotTakenError("unseen", f"{number}: which version was read is missing")
    if not _same_version(item.get("written_at"), seen):
        name = _name(item["facts"].get("companion_name"))
        raise NotTakenError("changed", CHANGED.format(number=number, name=name))
    if kind == "accept" and not _words(item["text"].get("recommendation")):
        raise NotTakenError("kind", f"{number} has no recommendation to accept")
    return item["written_at"]


def answer(
    place: Place, number: str, kind: str, *, seen: str | None, text: str | None, now: datetime
) -> dict:
    """Writes the owner's answer once: `code` `given`, or `waiting` when the same one already waits,
    and `given`, the answer that lies there now. Raises `NotTakenError`, also when a yes or no of
    another kind waits. `seen`: the `written_at` of the question as it was shown."""
    if kind not in KINDS:
        raise NotTakenError("kind", f"{number}: a companion's question takes {', '.join(KINDS)}")
    text = _text_of(number, text)
    if not place.folder.is_dir():
        raise NotTakenError("board", f"{number}: the board from weside can't be read")
    with _locked(place):
        # The answers first: one the carrier sends between the two reads is still seen as waiting.
        lying = _given(place)[0]
        item = _asked(_board(place), number)
        version = _version(item, number, kind, seen)
        mine = [a for a in lying if a.get("question_key") == item["key"]]
        for old in mine:
            if old["kind"] == kind and (kind in CLOSING or old.get("text") == text):
                return {"code": "waiting", "given": old}
        for old in mine:
            if old["kind"] in CLOSING:
                said = WAITING.format(number=number, kind=KINDS[old["kind"]])
                raise NotTakenError("waiting", said)
        # the carrier sends a question's answers in this order
        at = max([now, *(_instant(a["answered_at"]) + timedelta(milliseconds=1) for a in mine)])
        given = {
            "client_answer_id": str(uuid.uuid4()),
            "question_key": item["key"],
            "question_id": number,
            "companion_name": companion_name(item["facts"].get("companion_name")) or None,
            "kind": kind,
            "text": text,
            "question_written_at": version,
            "seen_answer": None,  # the carrier's file says nothing of answers: not compared
            "answered_at": at.astimezone(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
        }
        _write(place, given)
    return {"code": "given", "given": given}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="crew_terminal_answers.py", description=__doc__.split("\n")[0]
    )
    verbs = p.add_subparsers(dest="verb", required=True)
    v = verbs.add_parser("view")
    a = verbs.add_parser("answer")
    a.add_argument("number")
    a.add_argument("kind", choices=tuple(KINDS))
    a.add_argument("--seen", help="the question's written_at as it was shown")
    for verb in (v, a):
        verb.add_argument("--crew", required=True, metavar="FILE")
    args = p.parse_args(argv)
    crew_path = Path(args.crew)
    try:
        with contextlib.redirect_stderr(io.StringIO()):  # its hints on keys: the pane shows stderr
            crew = crew_mod.load(crew_path)
        place = place_of(crew_path, crew, crew_path.parent.parent)
    except crew_mod.CrewError as exc:
        print(f"crew_terminal_answers.py: {exc}", file=sys.stderr)
        return 1
    now = datetime.now(timezone.utc)
    if args.verb == "view":
        print(json.dumps(view(place, now) if place else {"off": True}, ensure_ascii=False))
        return 0
    try:
        if place is None:
            raise NotTakenError("board", f"{args.number}: the board from weside can't be read")
        answer(place, args.number, args.kind, seen=args.seen, text=None, now=now)
    except NotTakenError as exc:
        print(exc, file=sys.stderr)
        return 4
    except OSError as exc:
        print(f"{args.number}: {exc.strerror or 'not written'}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
