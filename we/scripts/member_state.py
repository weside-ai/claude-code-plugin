"""The state text a companion's session keeps for its weside side, and when it has gone stale.

One text per member of the crew, `<state dir>/member-state/<member key>.json` (`text`,
`written_at`, `session_id`, `checkout`; mode 600, replaced whole). `board.py state-text` writes it,
the collector (`command_center/crew_document.py`) sends it to the circle of `checkout`, and it
outlives its session: the member's next one overwrites it. It is no field of board.json, whose
`set` prints the whole line back into the session and whose `remove` would take the text along.

Who may write: a session bound to a companion (`identity_cache.py bind`) that is a member of the
crew by its shown name, the name weside knows it by, and only that member's text. A name that
fits two members is nobody's. Two crews that share a state directory and a member key would share the
file: a text whose `checkout` belongs to another crew file is neither overwritten nor named.

**Stale** is a text older than one of these, in the board's logs of which only the tails are read:

- a question of this session asked or closed, or an answer to one. Its own are those with its id
  as `asker_id`, else those asked under its name;
- a move of a key on the session's own board line;
- `INPUTS` inputs since the text, and then not before `INPUTS_AFTER` has passed. This one is for
  what no log shows, a decision made in the chat.

Without a text the same counts from the first input at which the hook saw none (`since`), so a
new member is not told its whole history.

The reminder comes once, by `hooks/news_on_prompt.py` on the next input, and again only after a
new text went stale. `board.py set state=parked` prints it also when it was already said. What the
hook remembers lies beside the text in `<member key>.seen` (which text it is about, `since`, the
inputs, whether it told). That file ends in no `.json`, because the collector writes a new document
when one of those changes. `log.jsonl` gets one line per reminder and per text (`ts`, `member`,
`event`: `reminded`, `parked` or `written`, `cause`), never the text: from it the crew reads whether
a reminder is followed by a new text.

`on_prompt` runs on every input of every session. So: no subprocess, no network, no lock, and
every error ends in silence. A session without a bound companion costs one file read.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import crew as crew_mod
import crew_circle
import crew_lookup
from identity_cache import read_binding
from redaction import redact, redacted_kinds
from wake_poller import _write_atomic

FOLDER = "member-state"
LOG = "log.jsonl"
MAX_CHARS = 3000  # the collector and weside cut there
INPUTS = 20
INPUTS_AFTER = timedelta(minutes=60)
SHOWN = 5  # events the line names, the rest is counted
QUESTIONS_TAIL = 512 * 1024  # a question's line holds its whole text
LOG_TAIL = 128 * 1024

PARTS = (
    ("With the owner", "<each point with its question number, or none>"),
    (
        "Stance",
        "<and recommendation; also what was decided or settled since the last text, or none>",
    ),
    ("Why", "<the reason, or none>"),
    ("Next", "<the next step, or none>"),
)
FORM = "\n".join(f"{label}: {hint}" for label, hint in PARTS)
_LABEL = re.compile(rf"^[ \t]*({'|'.join(label for label, _ in PARTS)})[ \t]*:", re.I | re.M)

# What reaches the line comes from logs other sessions write: ids, keys and states, no free text.
_QUESTION = re.compile(r"Q[0-9]{1,9}")
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,39}")
_STATE = re.compile(r"[a-z_]{1,20}")
# `pruned` and `closed` only tidy up after an answer
_CLOSED = ("withdrawn", "superseded", "replaced")
_ANSWERS = {
    **dict.fromkeys(("accept", "deny", "followup", "update"), "answered"),
    **dict.fromkeys(("withdraw", "pr_merged", "pr_closed"), "closed"),
    "stale_head": "to be answered again",  # a line of an older log
}


class Member(NamedTuple):
    slug: str
    crew_file: Path
    crew: dict
    folder: Path
    board: Path


# --- who and where ------------------------------------------------------------------------------


def _shown(slug: str, entry: dict) -> str:
    return str(entry.get("name") or slug).strip().casefold()


def member_of(crew: dict, companion: str) -> str | None:
    """The key of the one member shown under this name, None for none or two."""
    wanted = companion.strip().casefold()
    found = [s for s, e in crew_mod.members(crew).items() if _shown(s, e) == wanted]
    return found[0] if len(found) == 1 else None


def _called(crew: dict, name: Any) -> set:
    """The keys of the members a name can mean, by key or shown name."""
    wanted = str(name or "").strip().casefold()
    return {s for s, e in crew_mod.members(crew).items() if wanted in (s.casefold(), _shown(s, e))}


def find_member(cwd: str | Path, companion: str, board: Path | None = None) -> Member | None:
    """`companion` as a member of the crew `cwd` belongs to, None without a crew or a membership.
    From the main checkout, as the collector finds it. Raises `CrewError` for a broken crew file."""
    path = crew_mod.find(crew_lookup.checkout_of(cwd))
    if path is None:
        return None
    crew = crew_mod.load(path, paths=False)
    slug = member_of(crew, companion)
    if slug is None:
        return None
    named = crew.get("state_dir")
    if isinstance(named, str) and named.strip():
        # `path` lies in the main checkout already, so `crew.state_dir` need not ask git for it
        crew = {**crew, "state_dir": str(path.resolve().parent / Path(named.strip()).expanduser())}
    return Member(
        slug,
        path.resolve(),
        crew,
        crew_mod.state_dir(path, crew) / FOLDER,
        board or crew_mod.board_file(path, crew),
    )


def bound_companion(session_id: str, env: Any = None) -> str | None:
    """The companion this session is bound to; None where its pin names another one."""
    env = os.environ if env is None else env
    bound = read_binding(session_id)
    pin = str(env.get("WESIDE_COMPANION") or "").strip()
    return None if bound and pin and pin.casefold() != bound.casefold() else bound


# --- the text -----------------------------------------------------------------------------------


def refusal(text: str) -> str | None:
    """Why this is no state text, None when it is one. Never quotes the text."""
    if len(text) > MAX_CHARS:
        return f"the text has {len(text)} characters, at most {MAX_CHARS} are kept"
    first: dict = {}
    for found in _LABEL.finditer(text):
        first.setdefault(found.group(1).casefold(), found)
    labels = [label for label, _ in PARTS]
    missing = [label for label in labels if label.casefold() not in first]
    if missing:
        return f"no line starts with {', '.join(f'`{label}:`' for label in missing)}"
    marks = [first[label.casefold()] for label in labels]
    if marks[0].start() != 0 or any(a.start() > b.start() for a, b in zip(marks, marks[1:])):
        return f"the parts stand in this order, with nothing before them: {', '.join(labels)}"
    ends = [m.start() for m in marks[1:]] + [len(text)]
    empty = [
        label
        for (label, hint), mark, end in zip(PARTS, marks, ends)
        if text[mark.end() : end].strip() in ("", hint)
    ]
    return f"empty: {', '.join(empty)} (write `none` where there is nothing)" if empty else None


def write(
    member: Member, text: str, session_id: str, checkout: str | None, now: datetime
) -> tuple[str, list]:
    """Keep `text` as the member's; returns its time and the kinds of what was redacted. Raises
    `ValueError` with the reason for a refused text, and the old one stays."""
    kept, kinds = redact(text.strip()), redacted_kinds(text)
    why = refusal(kept)
    if _is_another_crews(member):
        why = f"another crew's member `{member.slug}` keeps its text in {member.folder}; one of the two needs a `state_dir` of its own"
    if why:
        raise ValueError(why)
    seen = _seen(member, _written_at(member), now)
    at = _iso(now)
    doc = {"text": kept, "written_at": at, "session_id": session_id, "checkout": checkout}
    _folder(member)
    _write_atomic(member.folder / f"{member.slug}.json", json.dumps(doc, ensure_ascii=False))
    _log(member, "written", ["reminded" if seen["told"] else "unasked"], now)
    return at, kinds


def _folder(member: Member) -> None:
    member.folder.mkdir(parents=True, exist_ok=True, mode=0o700)


def _kept(member: Member) -> dict:
    """The member's file; empty without one, also for a file that is none any more."""
    try:
        data = json.loads((member.folder / f"{member.slug}.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) and isinstance(data.get("text"), str) else {}


def _is_another_crews(member: Member) -> bool:
    """By the crew and not by the path: a crew's repos, worktrees and checkouts share one."""
    place = _kept(member).get("checkout")
    if not isinstance(place, str) or not Path(place).is_dir():
        return False
    path = crew_mod.find(crew_lookup.checkout_of(place))
    if path is None or path.resolve() == member.crew_file:
        return False
    return crew_mod.crew_id(path) != crew_mod.crew_id(member.crew_file)


def _written_at(member: Member) -> str | None:
    data = _kept(member)
    return data.get("written_at") if _time(data.get("written_at")) else None


# --- what the hook remembers --------------------------------------------------------------------


def _fresh(written_at: str | None, now: datetime) -> dict:
    return {"text": written_at, "since": written_at or _iso(now), "inputs": 0, "told": False}


def _seen(member: Member, written_at: str | None, now: datetime) -> dict:
    """What is remembered about this text; anything about another one is over."""
    try:
        seen = json.loads((member.folder / f"{member.slug}.seen").read_text(encoding="utf-8"))
        if seen["text"] == written_at and _time(seen["since"]):
            return {**_fresh(written_at, now), **seen, "inputs": int(seen["inputs"])}
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        pass
    return _fresh(written_at, now)


def _keep_seen(member: Member, seen: dict) -> None:
    _write_atomic(member.folder / f"{member.slug}.seen", json.dumps(seen))


def _log(member: Member, event: str, cause: list, now: datetime) -> None:
    row = {"ts": _iso(now), "member": member.slug, "event": event, "cause": cause}
    with contextlib.suppress(OSError):  # a number for later, never worth the line
        fd = os.open(member.folder / LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (json.dumps(row) + "\n").encode("utf-8"))
        finally:
            os.close(fd)


# --- what happened since ------------------------------------------------------------------------


def _tail(path: Path, size: int) -> list[dict]:
    """The JSON objects in the last `size` bytes of a log; a torn line is left out."""
    try:
        with open(path, "rb") as fh:
            start = max(fh.seek(0, os.SEEK_END) - size, 0)
            fh.seek(start)
            raw = fh.read(size)
    except FileNotFoundError:
        return []
    out = []
    for line in raw.split(b"\n")[1 if start else 0 :]:
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict):
                out.append(row)
    return out


def _board(member: Member) -> dict:
    try:
        data = json.loads(member.board.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def _rows(board: dict, field: str) -> list[dict]:
    rows = board.get(field)
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _events(member: Member, session_id: str, since: datetime) -> list[tuple]:
    """`(cause, words)` of what happened after `since`, oldest first; of a key's moves the last."""
    board = _board(member)
    lines = _rows(board, "sessions")
    line = next((x for x in lines if x.get("session_id") == session_id), None)
    line = line or next(
        (x for x in lines if _called(member.crew, x.get("name")) == {member.slug}), {}
    )
    own_name = str(line.get("name") or "").strip().casefold()
    if _called(member.crew, own_name) - {member.slug}:
        own_name = ""  # another member's name: what is asked under it is that one's

    def is_mine(row: dict) -> bool:
        if row.get("asker_id") == session_id:
            return True
        asked_by = str(row.get("session") or "").strip().casefold()
        return _called(member.crew, asked_by) == {member.slug} or bool(
            own_name and asked_by == own_name
        )

    def log(kind: str) -> Path:
        return member.board.with_name(f"{member.board.stem}-{kind}.jsonl")

    found: dict = {}

    def add(row: dict, cause: str, name: Any, form: re.Pattern, words: str) -> None:
        at = _time(row.get("ts"))
        if at and at > since and isinstance(name, str) and form.fullmatch(name):
            found[cause, name] = (at, cause, f"{name} {words}")

    questions = _tail(log("questions"), QUESTIONS_TAIL)
    posted = [q for q in questions if q.get("outcome") == "posted"]
    asked = [q for q in posted + _rows(board, "owner_queue") if is_mine(q)]
    mine = {q["id"] for q in asked if isinstance(q.get("id"), str)}
    for row in questions:
        if row.get("id") not in mine:
            continue
        if row.get("outcome") == "posted":
            add(row, "asked", row["id"], _QUESTION, "asked")
        elif row.get("outcome") in _CLOSED:
            add(row, "closed", row["id"], _QUESTION, "closed")
    for row in _tail(log("answers"), LOG_TAIL):
        words = _ANSWERS.get(str(row.get("answer")))
        if words and row.get("id") in mine:
            add(row, "closed" if words == "closed" else "answered", row["id"], _QUESTION, words)
    keys = line.get("keys") if isinstance(line.get("keys"), list) else []
    for row in _tail(log("transitions"), LOG_TAIL) if keys else []:
        if row.get("key") in keys and _STATE.fullmatch(str(row.get("to"))):
            add(row, "moved", row["key"], _KEY, f"moved to {row['to']}")
    return [(cause, words) for _at, cause, words in sorted(found.values(), key=lambda e: e[0])]


# --- the line -----------------------------------------------------------------------------------


def _iso(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _time(text: Any) -> datetime | None:
    """A log's or a text's time to the second (Python 3.9 reads neither `Z` nor every fraction)."""
    if not isinstance(text, str):
        return None
    try:
        at = datetime.fromisoformat(re.sub(r"\.\d+", "", text.strip()).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def clock(at: datetime, now: datetime, zone: tzinfo) -> str:
    """`14:10`, with its date when that is not today."""
    here = at.astimezone(zone)
    today = here.date() == now.astimezone(zone).date()
    return here.strftime("%H:%M" if today else "%Y-%m-%d %H:%M")


def _reminder(
    member: Member, session_id: str, seen: dict, now: datetime, zone: tzinfo
) -> tuple[str, list] | None:
    """The line and its causes, None while the text holds."""
    since = _time(seen["since"])
    events = _events(member, session_id, since)
    if not events and seen["inputs"] >= INPUTS and now - since >= INPUTS_AFTER:
        events = [("inputs", f"{seen['inputs']} inputs")]
    if not events:
        return None
    words = [w for _cause, w in events[:SHOWN]]
    if len(events) > SHOWN:
        words.append(f"and {len(events) - SHOWN} more")
    at = clock(since, now, zone)
    head = (
        f"your state text is from {at}; since then"
        if seen["text"]
        else f"you have no state text yet; since {at}"
    )
    return f"weside: {head}: {', '.join(words)}", sorted({cause for cause, _w in events})


def _remind(
    cwd: str | Path, session_id: str, now: datetime, env: Any, board: Path | None, parked: bool
) -> str | None:
    companion = bound_companion(session_id, env)
    if companion is None:
        return None
    member = find_member(cwd, companion, board)
    if member is None or _is_another_crews(member):
        return None
    if crew_circle.circle_of(crew_lookup.checkout_of(cwd)) is None:
        return None
    seen = _seen(member, _written_at(member), now)
    if not parked:
        seen["inputs"] += 1
    due = None
    if parked or not seen["told"]:
        due = _reminder(member, session_id, seen, now, crew_mod.time_zone(cwd, env))
    seen["told"] = seen["told"] or due is not None
    # Before the line is said: where this cannot be kept, it would come at every input.
    _folder(member)
    _keep_seen(member, seen)
    if due is None:
        return None
    _log(member, "parked" if parked else "reminded", due[1], now)
    return due[0]


def _quietly(*args: Any) -> str | None:
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return _remind(*args)
    except Exception:  # neither an input nor a board line waits for a reminder
        return None


def on_prompt(cwd: str | Path, session_id: str, now: datetime, env: Any = None) -> str | None:
    """The prompt hook's line for this input, which it counts; None for nothing to say."""
    return _quietly(cwd, session_id, now, env, None, False)


def on_parked(cwd: str | Path, session_id: str, now: datetime, board: Path) -> str | None:
    """The same line when the session parks, also when the hook already said it."""
    return _quietly(cwd, session_id, now, None, board, True)
