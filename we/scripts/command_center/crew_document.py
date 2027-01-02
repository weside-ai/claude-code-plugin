#!/usr/bin/env python3
"""The crew document: what one weside circle sees of this machine, in one local file per circle.

Usage:
  crew_document.py once [--from DIR]     write the documents now (3: another collector holds the lock)
  crew_document.py loop [--from DIR]     the collector: every minute, and within seconds of a change of
                                         the board file, an answer, a delivery or a member's state
                                         text; between two documents it applies the owner's answers
                                         and commands from weside (`crew_answers.py`) and starts
                                         the crew's event poller when none runs

It serves the crew of `--from` (default the cwd) and writes `<state dir>/crew/<circle id>.json`, whole
and mode 600 (docs/board.md § The crew in weside: the files and their fields). It sends nothing, and
the documents ask no network: the `weside` CLI carries the file out. Until the crew's main repo names a
circle (`crew_circle.py`) nothing is written, not even the machine's id.

What may leave the machine is decided here, twice, and nowhere else:
- **By circle.** Each session, question, state text, change request and open end of the main repo and
  of every repo its `repos` lists goes into the document of the circle the main repo names, and into no
  other (`crew_lookup.py`: the rule). Work of any other repo is in none, whatever that repo names;
  its sessions are only counted (`without_circle`), those of another crew not even that. A place that
  cannot be told right now (a main repo of the directory unread, a repo two crews list, a folder gone)
  lets nothing new out: the item stays as the last document had it, or is in none. A question that was
  sent still closes there: its state, the verdict and the time go out (`STATE`), no words. A name
  (who holds an open end, who asked) goes only where every session it can mean is; one nobody can
  place stays here, and so does a board line that a session shares its name with only (`Run.where`).
  Tickets, escalations, the main verdict and a question asked before `board.py` wrote its place
  belong to the circle of the repo that holds the crew file. So does the load, and no other document
  has it or its two sources.
- **By field.** `FACTS` and `TEXT` are the contract's fields per kind; `_item` drops every other one,
  then `redact` runs over every string. Of the load (`load_of`) only numbers, times, two flags and
  words of a closed list leave; an account is its number, its alias has no field. Paths, host names,
  models, versions and an error's own sentence have no field; that sentence goes to stderr.

**Titles.** The label `security` on a ticket or a change request takes its title out of every title
field and what wakes it with it (`title_withheld`). A change request takes the rule of each ticket its
title or branch names as well, a question and an open end that of what they name. Not known counts
as yes, unless the last document knew better about the same title. `security` decides it from the
labels, here and nowhere else. A question's own `ask` and
`recommendation` stay: the owner decides on them.

**Honest times.** `written_at` is when an item last changed, found by comparing with the last document,
never when it was last looked at: that is its source's `collected_at`. `said_at` alone is no change.

**The load** (`load`: how full the machine and the accounts are) is what `hooks/board/limits.py` last
measured. The loop starts that beside the writing and never waits for it: a command that hangs must
not hold the document. Load, sources and gaps are no change of the content. A crew without the
command, like every circle but the home one, has `load` null; a failed command is a load whose part
is null, with the reason at its source.

**A source fails alone.** One that was not read says `read: false` with a code (`failed`, `stale`,
`missing`), keeps its last `collected_at`, and its items stay as last read. A source that is no longer
there (a repo dropped) stands for `FAREWELL_S` as read and empty, so a carrier that was down
still learns that its items are gone. GitHub is never asked here: the open PRs are what the
command centre's one reader left in its cache (`zentrale.load_slow`).

Two gaps stand beside `read: true` (`is_read`): `warming_up` on a part of the load, and
`awaiting_verdict` on `main`: it was read, and there is no test result yet, so no red
row stands and nobody may take the silence for green.

**Sessions of a profile of their own.** `claude agents` lists a session only under its own config
folder, so the listing is asked once per claude-swap profile too (`session_listing.listings`, `Run.listing`).
Every row then takes the one way through `place_sessions`. The rows each profile listed last stay
on the machine, in `PROFILES` beside the documents: while a profile cannot be read they say which
sessions are its, and those stay as last read as long as their process runs.

**Whether a member's session runs** (`running` in `members`). True when its row is in the document;
false only when every listing was read and no live session, whatever its folder, is that member's;
null otherwise: a listing unread or with a row nobody can use, or a live session of the member that is
in no document or has its name with a number behind it.

**What a session was started as** (role, companion) stands in its process's environment. Where that
cannot be read (`start.env_values` is None: no `/proc`), the session's own note says it
(`crew_circle.note_session`, `Run.environment`); a note without a live session goes (`drop_notes`).

**A parked session waits for nobody**, whatever its line or an open `blocked` event still names; only
an open question of its own makes it wait (`Run.parked`).

**The machine's id** (`document_id`) is one random value in `~/.weside/crew/document_id`, made once.
A file that cannot be read is an error naming it, never a reason for a new id: weside would refuse
the new one until someone moves the board.

**The brief** (`crew_brief.py`) is the one file whose own sentences leave: the one the crew file
names, into the circle of the repo that holds the crew file. While it cannot be read, no line of it
is in the document, not the last one either.

The plugin starts no collector: the `weside` CLI's background service does, through
`we-crew-collector`, and starts it again after the loop ended by itself (exit 0) because the installed
plugin changed. While none runs, nothing leaves the machine.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "hooks" / "board"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import board as boardlib  # noqa: E402
import ci_source  # noqa: E402
import ci_state  # noqa: E402
import crew as crew_mod  # noqa: E402
import crew_brief  # noqa: E402
import crew_circle  # noqa: E402
import crew_commands  # noqa: E402
import crew_lookup  # noqa: E402
import crew_view  # noqa: E402
import crew_wishes  # noqa: E402
import flow_intervals as fi  # noqa: E402
import flow_report as fr  # noqa: E402
import gh_source  # noqa: E402
import identity_cache  # noqa: E402
import limits  # noqa: E402
import load_target  # noqa: E402
import open_ends  # noqa: E402
import plugin_install  # noqa: E402
import session_listing  # noqa: E402
import session_refresh  # noqa: E402
import start  # noqa: E402
import ticket_snapshot  # noqa: E402
import worker_launch  # noqa: E402
import worker_supervisor  # noqa: E402
import zentrale  # noqa: E402
from redaction import redact  # noqa: E402

SCHEMA_VERSION = 1
FACTS = {
    "brief": ("topic", "member", "line_no", "written_from"),
    "session": (
        "name",
        "role",
        "member",
        "crew_role",
        "is_companion",
        "state",
        "activity",
        "keys",
        "waiting_on",
        "blocked_kind",
        "since",
        "said_at",
        "started_by",
    ),
    "member_state": ("name", "written_by"),
    "work_item": (
        "state",
        "epic",
        "is_epic",
        "owners",
        "components",
        "priority",
        "title_withheld",
    ),
    "change_request": ("keys", "checks", "checks_since", "url", "title_withheld"),
    "open_end": (
        "section",
        "end_kind",
        "item",
        "holder",
        "for",
        "since",
        "red",
        "title_withheld",
    ),
    "question": (
        "question_id",
        "session",
        "session_name",
        "key",
        "cause",
        "question_kind",
        "urgent",
        "one_way",
        "change_url",
        "head",
        "state",
        "asked_at",
        "closed_at",
        "title_withheld",
        "answer",
        "answered_at",
        "answered_via",
        "delivered_to",
        "delivered_as",
        "delivered_at",
    ),
}
TEXT = {
    "brief": ("line",),
    "session": ("doing",),
    "member_state": ("state_text",),
    "work_item": ("title", "wakes_on"),
    "change_request": ("title",),
    "open_end": ("title",),
    "question": (
        "ask",
        "recommendation",
        "key_title",
        "skipped_finding",
        "skipped_finding_reason",
        "answer_text",
    ),
}
# what `title_withheld` empties, per kind
TITLES = {
    "work_item": ("title", "wakes_on"),
    "change_request": ("title",),
    "open_end": ("title",),
    "question": ("key_title",),
}
CUT = {"state_text": 3000, "wakes_on": 200}
TEXT_CHARS, FACT_CHARS, KEY_CHARS = 8000, 200, 200
SOURCE_CHARS, LIST_ITEMS = 64, 200
# the roles whose companion may order every backlog in weside; another member its own components
ORDERS_EVERY = ("product", "coordinator")
UNSTORABLE = re.compile("[\x00\ud800-\udfff]")
ACTIVITIES = (
    "working",
    "waiting:human",
    "waiting:ci",
    "blocked",
    "idle",
    "idle-after-end",
    "parked",
)
CHECKS = {"pass": "green", "fail": "red", "pending": "running"}
# a line's `via` in the contract's words; the pane writes none
VIA = {None: "board", "chat": "chat", "ticket": "ticket", "weside": "weside"}
SECURITY = "security"
LABELS_PAGE = 100  # what the PR query asks for: a full page may hide a label
EVERY_S = 60
POLL_S = 2
SETTLE_S = 5  # a burst of board writes is one document
LOCK_TRIES = 10
NOTE_S = 600  # a note this young may be of a session no listing has yet
LATE_PLACE = timedelta(minutes=5)  # how long after it was asked a listing may place a question
CLOSED_DAYS = 30
FAREWELL_S = 86400
ACTIVITY_WINDOW = timedelta(hours=2)
AWAITING = "awaiting_verdict"
# what `PROFILES` keeps of a row: enough to place its session and to see its process
ROW_FIELDS = ("sessionId", "pid", "name", "cwd", "kind", "status", "startedAt")
PROFILES = "profiles.last"  # no `.json`: neither side takes it for a document
# the load's parts: source, `every_s` (weside calls a source silent after three)
LOAD_SOURCES = {"load_machine": 120, "load_accounts": 600}
LOAD_WINDOWS = {"5h": 5, "7d": 168}
CPU_GAPS = ("first_reading", "counter_reset", "not_read")
ACCOUNTS_MAX, WINDOWS_MAX = 50, 4
# the largest value of each unit that is a reading; above it the value counts as not read
RATIO_MAX = 1_000_000  # the burn over a headroom near zero
PERCENT_MAX = 1_000
COUNT_MAX = 100_000  # cores, sessions, an account's number, hours
BYTES_MAX = 2**53  # every whole number up to it is exact for a reader in JavaScript
IDLE_ACCOUNT_S = 3600  # an account held out of use is not read: an older share says nothing
CIRCLE_FILE = re.compile(r"([1-9]\d*)\.json")
ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
UNKNOWN = object()  # a place nobody can tell right now


class DocumentError(Exception):
    """This run writes nothing; the message is for the terminal."""


class Log:
    """stderr, one line per finding and not again while it lasts."""

    def __init__(self):
        self.before: set = set()
        self.now: set = set()

    def __call__(self, line: str) -> None:
        if line not in self.before and line not in self.now:
            print(f"crew_document: {line}", file=sys.stderr, flush=True)
        self.now.add(line)

    def turn(self) -> None:
        self.before, self.now = self.now, set()


def iso(at: datetime | None) -> str | None:
    return open_ends.iso(at)


def github(repo: str) -> str:
    """The source's name of a repo, within the length the contract gives a name."""
    name = f"github {repo}"
    if len(name) <= SOURCE_CHARS:
        return name
    return f"{name[: SOURCE_CHARS - 9]}~{hashlib.sha256(name.encode()).hexdigest()[:8]}"


def stamp(value) -> str | None:
    """A time of any writer as the document writes it, None when it is none."""
    return iso(fi.parse_ts(value)) if isinstance(value, str) else None


# --- where an item belongs ---------------------------------------------------------------------


class Places:
    """Directory → circle for one run (module docstring § By circle)."""

    def __init__(self, crew_path: Path, home, log):
        self.crew_path, self.home, self.log = crew_path.resolve(), home, log
        self.known: dict = {}
        self.ident = crew_lookup.crew_id(self.crew_path)

    def ours(self, crew_file: Path) -> bool:
        """Two checkouts of one main repo are one crew, with this one's circle."""
        same = crew_file.resolve() == self.crew_path
        return same or crew_lookup.crew_id(crew_file) == self.ident

    def foreign(self, folder) -> bool:
        """Whether the folder is of another crew, for certain."""
        found = crew_lookup.lookup(crew_lookup.checkout_of(folder)).path
        return found is not None and not self.ours(found)

    def of(self, folder) -> int | None | object:
        """The circle's number, None for none (another crew's repo too), UNKNOWN."""
        if not isinstance(folder, str) or not folder:
            return None
        if folder not in self.known:
            self.known[folder] = self._read(folder)
        return self.known[folder]

    def _read(self, folder: str):
        if not Path(folder).is_dir():
            return UNKNOWN
        return self._told(crew_lookup.lookup(crew_lookup.checkout_of(folder)))

    def of_repo(self, repo: str) -> int | None | object:
        """The same for a repo on GitHub by its `owner/repo`: no checkout of it has to be here."""
        if repo == self.ident:
            return self.home
        return self._told(crew_lookup.by_name(repo))

    def _told(self, answer):
        if answer.kind == crew_lookup.UNKNOWN or not answer.sure:
            self.log(answer.why)
            return UNKNOWN
        return self.home if answer.path and self.ours(answer.path) else None


# --- items -------------------------------------------------------------------------------------


def _clean(value, chars: int):
    """A value that fits the contract: no empty string, no character weside cannot store."""
    if isinstance(value, str):
        return UNSTORABLE.sub("", redact(value))[:chars] or None
    if isinstance(value, (list, tuple)):
        return [_clean(v, chars) for v in value[:LIST_ITEMS] if v]
    if value is None or isinstance(value, bool):
        return value
    return redact(str(value))[:chars]


def item_key(key: str) -> str:
    """Redacted like every other string; what that takes away stays distinct by a hash."""
    clean = UNSTORABLE.sub("", redact(key))
    if clean == key and len(key) <= KEY_CHARS:
        return key
    return f"{clean[: KEY_CHARS - 13]}~{hashlib.sha256(key.encode('utf-8', 'replace')).hexdigest()[:12]}"


def _again(item: dict) -> dict:
    """An item of the last document once more: today's fields and today's redaction."""
    return _item(*_key(item), item["source"], item["facts"], item["text"], item["written_at"])


# what still goes out of a question whose place cannot be told: that the owner is done with it
STATE = ("state", "closed_at", "answer", "answered_at", "answered_via")


def question_key(qid: str, asked: dict, q: dict) -> str:
    """A question's key: its own id, or for one asked before the log had ids a hash of its number
    and time. No crew id in it: that comes from an address and may name a host, and it changes
    when git does not answer. The same line gives the same key, so an answer finds its question."""
    when = asked.get("ts") or q.get("ts") or q.get("since")
    return asked.get("uid") or hashlib.sha256(f"{qid} {when}".encode()).hexdigest()[:32]


def asked_questions(lines: list, board: dict):
    """(number, its `posted` line, its fields) of every question of the log, then of those only the
    board has: what a key is computed over."""
    asked: dict = {}
    for x in lines:
        if x.get("outcome") == "posted":
            asked.setdefault(x.get("id"), x)
    queue = {
        q["id"]: q
        for q in board.get("owner_queue") or []
        if isinstance(q, dict) and isinstance(q.get("id"), str)
    }
    for qid in dict.fromkeys([*asked, *queue]):
        line = asked.get(qid, {})
        yield qid, line, {**line, **queue.get(qid, {})}


def security(labels) -> bool | None:
    """Whether the label that holds a title back is among them; None when they are not known."""
    if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
        return None
    return any(x.strip().casefold() == SECURITY for x in labels)


def _item(kind: str, key: str, source: str, facts: dict, text: dict, at=None) -> dict:
    """One item with the contract's fields and no other. `at` is the source's own time of the value,
    replaced by `_dated`."""
    return {
        "kind": kind,
        "key": item_key(str(key)),
        "source": source,
        "written_at": at,
        # a line's number is the one fact weside takes as a number
        "facts": {
            f: facts.get(f) if f == "line_no" else _clean(facts.get(f), FACT_CHARS)
            for f in FACTS[kind]
        },
        "text": {f: _clean(text.get(f), CUT.get(f, TEXT_CHARS)) for f in TEXT[kind]},
    }


def _key(item: dict) -> tuple:
    return item["kind"], item["key"]


def _value(item: dict) -> dict:
    """What counts as a change: every field but `said_at`."""
    return {**item["facts"], "said_at": None, **item["text"]}


def _dated(item: dict, prior: dict | None, now: str) -> dict:
    """`item` with the time its value last changed: kept while the value stands; for a new value the
    source's own time where that lies after the last one, else now."""
    own = item["written_at"]
    if item["kind"] == "brief":
        return item  # the day the line was written, whenever it is sent
    if item["kind"] == "member_state":
        return {**item, "written_at": own or now}  # written again in the same words is a new time
    if prior is None:
        return {**item, "written_at": min(own, now) if own else now}
    if _value(prior) == _value(item):
        return {**item, "written_at": prior["written_at"]}
    fits = own and prior["written_at"] < own <= now
    return {**item, "written_at": own if fits else now}


class Titles:
    """Whose title is held back (module docstring § Titles): True, False, or None for not known."""

    REFERS = ("keys", "key", "item", "change_url")

    def __init__(self, pattern: str, tickets: dict, prs: dict):
        self.pattern, self.tickets, self.prs = pattern, tickets, prs
        self.projects = {re.sub(r"\d+$", "", k) for k in tickets}

    def _find(self, text, flags=0) -> list:
        return [m.group(0) for m in re.finditer(self.pattern, str(text or ""), flags)]

    def keys(self, title, branch=None, doubt=True) -> list:
        """The ticket keys a title and a branch name. In lower case `phase-2` looks like one too:
        there each one of a project the snapshot knows counts, and a branch's first where nothing
        else is named. Without a snapshot no project is known, and with `doubt` all count."""
        found = self._find(title) + self._find(branch)
        for text in (title, branch):
            for i, k in enumerate(self._find(text, re.IGNORECASE)):
                key = k.upper()
                known = re.sub(r"\d+$", "", key) in self.projects or (doubt and not self.projects)
                if known or (text is branch and i == 0 and not found):
                    found.append(key)
        return list(dict.fromkeys(found))

    def story(self, key: str) -> bool | None:
        found = [security(r.get("labels")) for r in self.tickets.get(key, [])]
        return True if True in found else False if False in found else None

    def named(self, *texts) -> bool | None:
        """The rule of every ticket the texts name; False where they name none."""
        return self.any(*(self.story(k) for t in texts for k in self.keys(t)))

    def change(self, ref: str) -> bool | None:
        pr = self.prs.get(ref)
        if pr is None:
            return None
        nodes = (pr.get("labels") or {}).get("nodes")
        labels = [(n or {}).get("name") for n in nodes] if isinstance(nodes, list) else None
        own = security(labels)
        if own is False and len(labels) >= LABELS_PAGE:
            own = None
        return self.any(own, *map(self.story, self.keys(pr.get("title"), pr.get("headRefName"))))

    @staticmethod
    def any(*of) -> bool | None:
        return True if True in of else None if None in of else False

    def of(self, item: dict, decided: dict) -> bool | None:
        """The rule for one finished item, by what it names; `decided`: (kind, key) → the rule its
        own item in this document got, so an open end never knows less than what it points at."""
        facts, text = item["facts"], item["text"]
        if item["kind"] == "work_item":
            return self.story(item["key"])
        if item["kind"] == "change_request":
            return self.change(item["key"])
        if item["kind"] == "question":
            ref = open_ends._pr_ref(facts["change_url"]) if facts["change_url"] else None
            own = self.named(facts["key"], text["key_title"])
            return self.any(own, *([self.change(ref)] if ref else []))
        end = facts["end_kind"]
        if (end, facts["item"]) in decided:
            return decided[end, facts["item"]]
        if end in ("work_item", "change_request"):
            return (self.story if end == "work_item" else self.change)(facts["item"])
        return None if end in ("question", "escalation") else self.named(text["title"])

    def hold(self, item: dict, prior: dict | None, decided: dict) -> None:
        """Sets `title_withheld` on `item` and empties its titles. `rule` is one its reader found. Not
        known is held back, unless the last document knew better about this very title."""
        kind = item["kind"]
        if kind not in TITLES:
            return
        rule = item.pop("rule") if "rule" in item else self.of(item, decided)
        if rule is None:
            rule = not (
                prior
                and prior["facts"]["title_withheld"] is False
                and all(prior["text"][f] == item["text"][f] for f in TITLES[kind])
                and all(prior["facts"].get(f) == item["facts"].get(f) for f in self.REFERS)
            )
        item["facts"]["title_withheld"] = rule
        if rule:
            item["text"].update(dict.fromkeys(TITLES[kind]))
        decided[kind, item["facts"]["question_id"] if kind == "question" else item["key"]] = rule


# --- the load ----------------------------------------------------------------------------------


def number(value, most: int, digits: int | None = None):
    """A number the contract takes, else None: from 0 to `most`; whole without `digits`."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 <= value <= most:  # NaN fails too
        return None
    return int(value) if digits is None else round(float(value), digits)


def account(a: dict, until: datetime) -> dict:
    """One account by its number. An idle one with an old reading, or none, has no shares."""
    at = fi.parse_ts(a.get("measured_at"))
    enabled = a.get("enabled") is True
    old = at is None or until - at > timedelta(seconds=IDLE_ACCOUNT_S)
    windows = [
        {
            "hours": number(w.get("hours"), COUNT_MAX),
            "used_percent": number(w.get("used_percent"), PERCENT_MAX, 2),
            "resets_at": stamp(w.get("resets_at")),
            "line_percent": number(w.get("line_percent"), PERCENT_MAX, 2),
        }
        for w in (a.get("windows") or [])[:WINDOWS_MAX]
    ]
    return {
        "number": number(a.get("number"), COUNT_MAX),
        "active": a.get("active") is True,
        "enabled": enabled,
        "measured_at": iso(at),
        "windows": windows if enabled or not old else [],
    }


def load_of(found: dict | None, until: datetime) -> tuple:
    """(the contract's load, {source: (when it was read, gap)}) of a result of `limits.py`; None:
    nothing measured yet. A part is null unless its source is read."""
    empty = {"value": None, "bound_by": None, "machine": None, "accounts": None}
    if found is None:
        return empty, dict.fromkeys(LOAD_SOURCES, (None, "not_measured"))
    got = load_target.answer(found, until.timestamp())  # None: a crew without a target
    if "printed" not in found:
        if got:
            empty.update(target_percent=got["target"], state=None)
        return empty, dict.fromkeys(LOAD_SOURCES, (None, "failed"))
    printed, older = found["printed"], limits.age(found, until.timestamp())
    parts = limits.load(printed, older=older)
    pod, quota = parts["pod"], parts["quota"]

    ratio = number(pod["ratio"], RATIO_MAX, 2)
    gap = limits.code(printed.get("pod"), pod) or (None if ratio is not None else "not_measured")
    measured = until - timedelta(seconds=max(0, pod.get("age_s", older)))
    if got:  # the machine's part is the safe shares; the ratio of `pod` says nothing about it
        gap = got["gap"]
        if got["age_s"] is not None:
            measured = until - timedelta(seconds=got["age_s"])
    sources = {"load_machine": (None if gap == "failed" else iso(measured), gap)}
    cpu_gap = pod.get("cpu_gap")
    machine = {
        "ratio": ratio,
        "memory_used_bytes": number(pod.get("memory_used_bytes"), BYTES_MAX),
        "memory_usable_bytes": number(pod.get("memory_usable_bytes"), BYTES_MAX),
        "memory_reserved_bytes": number(pod.get("memory_reserved_bytes"), BYTES_MAX),
        "cpu_used_cores": number(pod.get("cpu_used_cores"), COUNT_MAX, 2),
        "cpu_limit_cores": number(pod.get("cpu_limit_cores"), COUNT_MAX, 2),
        "cpu_gap": cpu_gap if cpu_gap in CPU_GAPS else None,
        "sessions": number(pod.get("sessions"), COUNT_MAX),
        "sessions_max": number(pod.get("max_sessions"), COUNT_MAX),
    }

    items = [account(a, until) for a in found["accounts"][:ACCOUNTS_MAX]]
    times = [i["measured_at"] for i in items if i["enabled"]]
    oldest = min(times) if times and None not in times else None
    ratio = number(quota["ratio"], RATIO_MAX, 2)
    gap = limits.code(printed.get("quota"), quota) or (
        None if ratio is not None else "not_measured"
    )
    if found.get("accounts_gap"):
        gap, oldest = "failed", None  # no ratio without its accounts
    elif oldest is None and gap in (None, "warming_up"):
        gap = "not_measured"
    sources["load_accounts"] = (oldest and min(oldest, iso(until)), gap)
    accounts = {
        "ratio": ratio,
        "window_hours": LOAD_WINDOWS.get(quota.get("window")),
        "items": items,
    }

    load = {
        **empty,
        "machine": machine if is_read(sources["load_machine"][1]) else None,
        "accounts": accounts if is_read(gap) else None,
    }
    if got:
        if load["machine"]:
            load["machine"]["safe"] = got["safe"]
        load["target_percent"] = got["target"]
        load["state"] = got["state"] if load["machine"] else None
    ratios = {k: load[k]["ratio"] for k in ("accounts", "machine") if load[k]}
    if len(ratios) == 2 and None not in ratios.values():
        load["bound_by"] = max(ratios, key=ratios.get)
        load["value"] = ratios[load["bound_by"]]
    return load, sources


def is_read(gap: str | None) -> bool:
    """Whether a source with this gap was read: a use still being measured has its accounts, and main
    without a test result yet was asked."""
    return gap in (None, "warming_up", AWAITING)


# --- one run -----------------------------------------------------------------------------------


class Run:
    """Reads every source once and sorts its items by circle."""

    def __init__(self, crew_path, crew, home, until, log, prior, agents, cache):
        self.crew_path, self.crew, self.home, self.until = crew_path, crew, home, until
        self.log, self.prior, self.agents, self.cache = log, prior, agents, cache
        self.now = iso(until)
        self.places = Places(crew_path, home, log)
        self.items: list = []  # (circle, item)
        self.sources: dict = {}  # circle → {name: source}
        self.without = 0
        humans = crew_mod.humans(crew) if crew else {}
        self.humans = [h["name"] for h in humans.values() if h.get("name")]
        self.members_of = {home}  # circles a repo of the crew names
        self.board: dict = {}
        self.view: list = []
        self.rows: list = []
        self.roots: list = []
        self.session_gap = None
        self.load = None
        self.brief_gap = None
        self.writes: dict | None = None  # the access a wish is carried out with, None: no offer
        self.repo_circle: dict = {}
        self.doubted: set = set()  # the circles of repos that cannot be placed right now
        # session id or name → every circle a session of it is in (None: none, UNKNOWN: not told)
        self.where: dict = {}
        self.live_in: set = set()
        self.session_read = False  # the default listing was
        self.unread_listing = False  # a profile's sessions are not known
        self.live_members: set = set()  # who has a live session, wherever it stands

    # placing

    def before(self, circle, kind: str, key: str) -> dict | None:
        return self.prior.get(circle, {}).get("by_key", {}).get((kind, key))

    def place(self, folder, kind: str, key: str):
        """The circle of `folder`; where it cannot be told, the one the item had."""
        circle = self.places.of(folder)
        return self.had(kind, key) if circle is UNKNOWN else circle

    def named(self) -> set:
        """The circles a repo of the crew or a live session names, or may name still."""
        return self.members_of | self.live_in | set(self.repo_circle.values()) | self.doubted

    def had(self, kind: str, key: str):
        """The circle whose last document has the item, while it is still named (`named`) or
        nobody can tell whether it is."""
        named = self.named()
        sure = not self.session_gap and UNKNOWN not in map(self.places.of, map(str, self.roots))
        found = (c for c in self.prior if self.before(c, kind, key))
        return next((c for c in found if c in named or not sure), None)

    def seen(self, who, circle) -> bool:
        """Whether every session `who` can mean is in `circle`. Not found is no: a name nobody can
        place stays here."""
        return bool(who) and circle is not None and self.where.get(who) == {circle}

    def only_place(self, who):
        """The one circle of `who`; None when there is none, or a doubt."""
        found = (self.where.get(who) if who else None) or {None}
        circle = next(iter(found))
        return circle if len(found) == 1 and circle is not UNKNOWN else None

    def keep(self, kind: str, key: str, circles=None) -> None:
        """The item as last read, in each circle that had it: nothing new goes out on a doubt."""
        for circle in self.prior if circles is None else circles:
            item = self.before(circle, kind, key)
            if item:
                self.add(circle, _again(item))

    def add(self, circle, item: dict) -> None:
        if circle is not None:
            self.items.append((circle, item))

    def source(self, circle, name: str, at: str | None, gap: str | None, every_s: int = EVERY_S):
        if circle is None:
            return
        last = self.prior.get(circle, {}).get("sources", {}).get(name) or {}
        self.sources.setdefault(circle, {})[name] = {
            "collected_at": at or last.get("collected_at"),
            "every_s": every_s,
            "read": is_read(gap),
            "gap": gap,
        }

    def every(self, name: str, gap: str | None) -> None:
        """A source every document has."""
        for circle in self.circles():
            self.source(circle, name, None if gap else self.now, gap)

    def circles(self) -> set:
        """The circles that get a document: named by the crew's repos, by a live session's, or
        written before."""
        return (self.members_of | self.live_in | set(self.prior)) - {None}

    # reading

    def read(self) -> None:
        self.roots = [crew_lookup.checkout_of(self.crew_path.parent.parent)]
        for slug in crew_mod.members(self.crew):
            for _dotted, _value, path in crew_mod._member_places(self.crew_path, self.crew, slug):
                if path.is_dir() and path not in self.roots:
                    self.roots.append(path)
        self.members_of |= {self.places.of(str(r)) for r in self.roots} - {UNKNOWN, None}
        self.read_load()
        self.board_gap = board_gap = self.read_board()
        self.read_tickets()
        self.read_writes()
        self.read_github()
        self.session_gap = session_gap = self.read_sessions()
        self.session_read = session_gap is None
        self.every("board", board_gap)
        self.every("sessions", session_gap)
        self.every("member_states", self.read_member_states())
        self.read_brief()
        if not board_gap:
            self.read_questions()
            self.read_open_ends()
        if not session_gap:
            self.read_workers()

    def read_load(self) -> None:
        """The last measurement; none is made here (module docstring § The load)."""
        found = limits.last(self.crew_path) if self.home is not None else {"off": True}
        if found == {"off": True}:
            return
        if found is not None and "at" not in found:  # the crew file broke since this run read it
            self.keep_load()
            return
        try:
            self.load, sources = load_of(found, self.until)
            for line in ((found or {}).get("error"), (found or {}).get("accounts_gap")):
                if line:
                    self.log(line)
        except (
            ArithmeticError,
            AttributeError,
            KeyError,
            RecursionError,
            TypeError,
            ValueError,
        ) as exc:
            self.log(f"{limits.RESULT}: not read ({type(exc).__name__})")
            self.load, sources = load_of(None, self.until)  # a broken file counts as none
        for name, (at, gap) in sources.items():
            self.source(self.home, name, at, gap, LOAD_SOURCES[name])

    def keep_load(self) -> None:
        last = self.prior.get(self.home) or {}
        self.load = last.get("load")
        for name in LOAD_SOURCES if self.load else ():
            self.source(self.home, name, None, "failed", LOAD_SOURCES[name])

    def read_board(self) -> str | None:
        self.board_path = crew_mod.board_file(self.crew_path, self.crew)
        self.state = boardlib.StateDir(self.board_path)
        self.transitions, self.questions, self.answers, self.escalations = {}, [], [], {}
        self.deliveries, self.delivered = [], {}
        if not self.board_path.is_file():
            self.log(f"board: not found ({self.board_path})")
            return "missing"
        try:
            self.board = self.state.board()
            self.transitions = self.state.last_rows()
            self.questions, self.answers = self.state.questions(), self.state.answers()
            self.deliveries = self.state.deliveries()
            self.escalations = boardlib.fold_escalations(self.state.escalations())
        except (boardlib.BoardError, OSError, ValueError) as exc:
            self.log(f"board: not read ({exc})")
            return "failed"
        return None

    def read_tickets(self) -> None:
        flow = {**crew_mod.DEFAULTS["flow"], **(self.crew.get("flow") or {})}
        stale_min = float(flow["tickets_stale_min"])
        every_s = max(60, int(stale_min * 60 / 3))  # silent after three: the crew's own limit
        path = ticket_snapshot.path_for(self.board_path)
        stories, epics, line, fresh = ticket_snapshot.read_records(path, self.until, stale_min)
        parked = ticket_snapshot.read_board(path)
        self.tickets: dict = {}
        for records in (stories, epics, parked or {}):
            for key, rec in records.items():
                self.tickets.setdefault(key, []).append(rec)
        gap = None if fresh else "stale" if "stale" in line else "failed"
        if gap == "failed" and not path.is_file():
            gap = "missing"
        if gap:
            self.log(line)
        taken = None
        if stories or epics or fresh:
            with contextlib.suppress(OSError, ValueError):
                taken = stamp(json.loads(path.read_text(encoding="utf-8")).get("@taken"))
        self.source(self.home, "tickets", taken, gap, every_s)
        if not gap:
            self.work_items("tickets", {**stories, **epics}, set(epics))
        if flow["board_jql"]:
            second = gap or (None if parked is not None else "missing")
            self.source(self.home, "tickets board", taken if parked else None, second, every_s)
            if not second:
                rest = {k: v for k, v in parked.items() if k not in stories and k not in epics}
                self.work_items("tickets board", rest, {k for k in rest if rest[k].get("is_epic")})

    def read_writes(self) -> None:
        """Whether a wish to move a work item can be carried out: said only where the machine once
        did reach the ticketing system. The time stays that of the last success."""
        root = crew_wishes.main_checkout(self.crew_path)
        folder = crew_circle.folder(crew_mod.state_dir(self.crew_path, self.crew))
        self.writes = crew_wishes.offered(folder, root)
        if self.writes:
            at, gap = stamp(self.writes["worked_at"]), self.writes["gap"]
            self.source(self.home, crew_wishes.SOURCE, at, gap, crew_wishes.PROBE_S)

    def may_wish(self, slug: str, circle) -> dict:
        """The member's field, only where the machine carries wishes out."""
        if not self.writes or circle != self.home:
            return {}
        may = crew_wishes.may_wish(self.crew, slug, crew_wishes.main_checkout(self.crew_path))
        return {"may_wish": {a: _clean(v, FACT_CHARS) for a, v in may.items()}} if may else {}

    def work_items(self, source: str, records: dict, epics: set) -> None:
        for key, rec in records.items():
            last = self.transitions.get(key) or {}
            state = crew_mod.state_of_status(self.crew, rec["status"], last.get("to"))
            if state is None:
                self.log(f"{key}: status {rec['status']!r} is no state of board.states; left out")
                continue
            wakes = last.get("reopen") if last.get("to") == state == "on_hold" else None
            if self.board_gap and state == "on_hold":  # the board's log tells it, and was not read
                kept = self.before(self.home, "work_item", key)
                wakes = kept["text"]["wakes_on"] if kept else None
            facts = {
                "state": state,
                "epic": rec.get("epic"),
                "is_epic": key in epics,
                "owners": [self.owner(o) for o in rec.get("owners") or []],
                "components": rec.get("components") or [],
                "priority": rec.get("priority"),
            }
            text = {"title": rec.get("summary"), "wakes_on": wakes}
            item = _item("work_item", key, source, facts, text, rec.get("updated"))
            due = ticket_snapshot.due_date(rec.get("due"))
            if due:  # left out where unsaid, never null
                item["facts"]["due"] = due
            self.add(self.home, item)

    def owner(self, label: str) -> str:
        name = label[len("owner-") :] if label.startswith("owner-") else label
        found = crew_mod.member(self.crew, name)
        return found[0] if found else name.lower()

    def read_github(self) -> None:
        """The open PRs another reader left in the cache; no call from here."""
        project = fi.resolve_project(self.board_path, self.crew_path)
        slow = zentrale._int_keys(zentrale.load_slow(self.cache, project) or {})
        cached = {r["repo"]: r for r in slow.get("github") or [] if r.get("repo")}
        flow = {**crew_mod.DEFAULTS["flow"], **(self.crew.get("flow") or {})}
        limit = timedelta(minutes=float(flow["stale_min"]))
        every_s = max(60, int(limit.total_seconds() / 3))
        self.prs, self.repos, self.repo_circle, self.repo_gap = {}, [], {}, False
        for repo in gh_source.repos_of(self.crew_path, self.crew):
            name = github(repo)
            circle = self.places.of_repo(repo)
            doc = cached.get(repo)
            if circle is UNKNOWN:
                self.log(f"{name}: its circle cannot be told; nothing new leaves")
                for had in self.prior:  # what was read before stays, marked as not read
                    if name in self.prior[had]["sources"]:
                        self.source(had, name, None, "failed", every_s)
                        self.repo_gap = True
                        self.doubted.add(had)
                continue
            gap, at = None, None
            if doc is None:
                gap = "missing"
                self.log(f"{name}: not in the command centre's cache yet")
            elif doc.get("gap"):
                gap = "failed"
                self.log(f"{name}: not read ({doc['gap']})")
            else:
                at = fi.parse_ts(doc.get("fetched_at"))
                if at is None or self.until - at > limit:
                    gap = "stale"
                    self.log(f"{name}: stale since {doc.get('fetched_at')}")
                self.prs.update({f"{repo}#{n}": pr for n, pr in doc["prs"].items()})
            self.repo_circle[repo] = circle
            self.repo_gap = self.repo_gap or gap is not None
            self.source(circle, name, iso(at), gap, every_s)
            if not gap:
                self.repos.append(doc)
                for number, pr in doc["prs"].items():
                    self.change_request(circle, name, doc, number, pr)
        self.read_main(slow.get("main"), limit, every_s)

    def change_request(self, circle, source: str, doc: dict, number: int, pr: dict) -> None:
        checks = fr.head_contexts(pr)
        required = doc["required"].get(pr.get("baseRefName") or "", [])
        verdict, fails = fr.pr_verdict(checks, required)
        word = CHECKS[verdict] if checks else "none"
        if word == "red":
            times = [c.get("completed") or c.get("since") for c in checks if c["name"] in fails]
        elif word == "running":
            waiting = set(fr.pending_required(checks, required))
            times = [c["since"] for c in checks if c["name"] in waiting or c["v"] == "pending"]
        else:
            times = [c.get("completed") for c in checks]
        times = sorted(filter(None, map(stamp, times)))
        since = (times[-1] if word == "green" else times[0]) if times else None
        title, branch = pr.get("title") or "", pr.get("headRefName") or ""
        facts = {
            "keys": Titles(self.pattern(), self.tickets, {}).keys(title, branch, False),
            "checks": word,
            "checks_since": since,
            "url": f"https://github.com/{doc['repo']}/pull/{number}",
        }
        self.add(
            circle,
            _item(
                "change_request",
                f"{doc['repo']}#{number}",
                source,
                facts,
                {"title": title},
                since or stamp(pr.get("createdAt")),
            ),
        )

    def pattern(self) -> str:
        return (self.crew.get("naming") or {}).get("key") or fr.DEFAULT_KEY

    def read_main(self, main, limit, every_s: int) -> None:
        if not isinstance(main, dict) or main.get("state") in (None, "unread"):
            return
        at = fi.parse_ts(main.get("fetched_at"))
        gap = {"green": None, "red": None, "awaiting": AWAITING}.get(main["state"], "failed")
        if gap == "failed":
            self.log(str(main.get("line")))
        elif at is None or self.until - at > limit:
            gap = "stale"
        self.source(self.home, "main", iso(at), gap, every_s)
        if main["state"] == "red" and not gap:
            row = zentrale._row("main", "main", main["line"], "main", self.until)
            self.open_end(self.home, "red", {**row, "holder": "", "since": "unknown"}, "main")

    # sessions

    def read_sessions(self) -> str | None:
        lines = [x for x in self.board.get("sessions") or [] if isinstance(x, dict)]
        try:
            rows, held = self.listing() if self.agents is None else (self.agents, set())
        except worker_launch.LaunchError as exc:
            self.log(f"sessions: not read ({exc})")
            self.place_as_before()
            self.place_lines(lines)
            return "failed"
        self.rows = [dict(r) for r in rows if isinstance(r, dict)]
        live, now = crew_view.live_rows(self.rows), self.until.timestamp()
        ids = {r.get("pid"): str(r.get("sessionId") or "") for r in live}
        roll = session_refresh.roll_call(
            live, now=now, read_env=lambda pid: self.environment(ids.get(pid, ""), pid)
        )
        bare = [e for e in crew_view.entries(live, roll, [], now) if e["session_id"]]
        awake = [self.parked(x) or x for x in lines]
        full = [e for e in crew_view.entries(live, roll, awake, now) if e["session_id"]]
        doubts = self.place_sessions(bare)
        self.place_lines(lines)
        pids = {str(r.get("sessionId")): r.get("pid") for r in live}
        self.drop_notes(live)
        self.read_running(live, {e["session_id"]: e["role"] for e in bare})
        launched = self.launched()
        activity = self.activity()
        self.view = bare
        for without, e in zip(bare, full):
            sid = e["session_id"]
            [circle] = self.where[sid]
            if sid in doubts:
                self.keep("session", sid)
            elif sid in held:  # a known place counts, also when it has changed since
                self.keep("session", sid, [circle])
            elif circle is not None:
                line = crew_view._line_for(lines, sid, e["name"])
                mine = not line or self.line_in(line, circle)
                if mine and self.parked(line):
                    self.rest(activity, sid, e["name"], line)
                self.session(circle, e if mine else without, pids, launched, activity)
        return None

    def listing(self) -> tuple:
        """(the default listing with the sessions only an extra profile lists, the ids among them
        that are from a profile's last answer). All are asked at the same time, within one limit."""
        rows, read = session_listing.listings()
        told = session_listing.profiles_told() and session_listing.whole(rows)
        self.unread_listing = not told
        path = crew_circle.folder(crew_mod.state_dir(self.crew_path, self.crew)) / PROFILES
        last: dict = {}
        with contextlib.suppress(OSError, ValueError, TypeError):
            last = dict(json.loads(path.read_text(encoding="utf-8")))
        rows, held, seen = [r for r in rows if isinstance(r, dict)], set(), {}
        # a profile that answered comes first: another one's last answer is older
        for profile in sorted(read, key=lambda p: isinstance(read[p], str)):
            found = read[profile]
            unread = isinstance(found, str)
            self.unread_listing = self.unread_listing or unread or not session_listing.whole(found)
            if unread:
                self.log(f"sessions of profile {profile}: not read ({found})")
                found = last.get(profile)
            found = session_listing.profile_listed(found)
            seen[profile] = [{f: row.get(f) for f in ROW_FIELDS} for row in found]
            added = session_listing.add_profile_rows(rows, found)
            held |= set(added) if unread else set()
        # nothing is written until a circle is named (module docstring)
        if seen != last and self.members_of - {None}:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            replace(path, seen)
        return rows, held

    @staticmethod
    def parked(line: dict) -> dict | None:
        """A parked line without the wait it still names; None for any other line."""
        if line.get("state") != "parked":
            return None
        return {**line, "waiting_on": None, "blocked": None}

    def rest(self, activity: dict, sid: str, name: str, line: dict) -> None:
        """A parked session's wait in `activity` becomes the one of its oldest open question, or none."""
        act = activity.get(sid) or activity.get(name) or {}
        kind = act.get("kind") or ""
        if kind != "blocked" and (not kind.startswith("waiting:") or kind == "waiting:ci"):
            return
        opened, _obsolete = boardlib.open_questions(self.state, self.board)
        # a name goes over to the next session: it counts only where no id was written
        mine = [q for q in opened if (q.get("asker_id") or sid) == sid]
        mine = [q for q in mine if q.get("asker_id") or q.get("session") == name]
        asked = [t for t in (stamp(q.get("ts") or q.get("since")) for q in mine) if t]
        activity[sid] = (
            {"kind": "waiting:human", "since": min(asked, default=None)}
            if mine
            else {"kind": "idle", "since": stamp(line.get("since"))}
        )

    def place_as_before(self) -> None:
        """Without a listing: the names each circle was already shown."""
        for circle, last in self.prior.items():
            for item in last["by_key"].values():
                if item["kind"] == "session":
                    self.where[item["key"]] = {circle}
                    self.where.setdefault(item["facts"]["name"], set()).add(circle)

    def place_sessions(self, view: list) -> set:
        """Fills `where` from the listing; the ids whose folder tells no circle right now."""
        doubts = set()
        for e in view:
            sid, name = e["session_id"], e["name"]
            circle = self.places.of(e["cwd"])
            if circle is UNKNOWN:
                doubts.add(sid)
                circle = next((c for c in self.prior if self.before(c, "session", sid)), None)
                if circle is None:
                    self.log(f"session {name}: its folder tells no circle; left out")
            if circle is None and not self.other_crew(e["cwd"]):
                self.without += 1
            self.where[sid] = {circle}
            self.where.setdefault(name, set()).add(circle)
            self.live_in |= {circle} - {None}
        for r in self.rows:  # the ended ones the listing still holds
            sid, circle = str(r.get("sessionId") or ""), self.places.of(r.get("cwd"))
            if sid and sid not in self.where:
                self.where[sid] = {circle}
                if circle is not UNKNOWN or r.get("name") not in self.where:
                    self.where.setdefault(r.get("name"), set()).add(circle)
        return doubts

    def line_places(self, line: dict) -> set:
        """The circles that can stand behind a board line's name: its session's and the one its
        directory is in; UNKNOWN where neither tells."""
        found = set(self.where.get(line.get("session_id") or "", ()))
        cwd = self.places.of(line["cwd"]) if line.get("cwd") else UNKNOWN
        return found | {cwd} if cwd is not UNKNOWN or not found else found

    def place_lines(self, lines: list) -> None:
        """A line outlives its session and keeps an old name: its place counts for that name. One
        that says neither session nor directory adds nothing to a name that has a place."""
        for line in lines:
            name = line.get("name")
            tells = line.get("session_id") or line.get("cwd")
            if isinstance(name, str) and (tells or name not in self.where):
                self.where.setdefault(name, set()).update(self.line_places(line))

    def line_in(self, line: dict, circle) -> bool:
        """Whether what a board line says may leave to `circle`. A line goes over to the next
        session of its name, so an id is not enough: the directory it was written in decides, and a
        session the listing has must not stand elsewhere."""
        if circle is None or not line.get("cwd") or self.places.of(line["cwd"]) != circle:
            return False
        return self.where.get(line.get("session_id") or "", {circle}) == {circle}

    def other_crew(self, cwd) -> bool:
        """A session in another crew's repo is not one of ours that lacks a circle."""
        return bool(cwd) and Path(cwd).is_dir() and self.places.foreign(cwd)

    def launched(self) -> dict:
        """The launcher's newest line per worker: its ticket key and its starter's session."""
        try:
            lines, _bad = worker_launch.read_launched(worker_supervisor.state_dir())
        except (OSError, UnicodeDecodeError) as exc:
            self.log(f"launched.jsonl: not read ({exc})")
            return {}
        return {x["name"]: x for x in lines if x.get("name")}

    def activity(self) -> dict:
        """Session id (else name) → its interval that reaches now (`flow_intervals.now_rows`)."""
        since = self.until - ACTIVITY_WINDOW
        log_dir, zone = fi.settings_for(self.crew)
        try:
            built = fi.build(
                self.board_path if self.board_path.is_file() else None,
                worker_supervisor.state_dir(),
                log_dir,
                zone,
                self.crew,
                since,
                self.until,
                (),
                fi.resolve_project(self.board_path, self.crew_path),
                fi.running_ci(self.repos, self.until),
            )
        except (OSError, ValueError) as exc:
            self.log(f"activity: not read ({exc})")
            return {}
        rows = [r for r in built["intervals"] if not r["kind"].startswith("stage:")]
        out = {}
        for r in fi.now_rows({**built, "intervals": rows}):
            sid = (built["lanes"].get(r["who"]) or {}).get("session_id")
            edge = fi.parse_ts(r["since"]) - since < timedelta(seconds=2 * built["interval_s"])
            out[sid or r["who"]] = {**r, "since": None if edge else r["since"]}
        return out

    def session(self, circle, e: dict, pids: dict, launched: dict, activity: dict):
        sid, name = e["session_id"], e["name"]
        worker = e["role"] == "worker"
        pin, found = (None, None) if worker else self.companion(sid, name, pids.get(sid))
        if circle not in self.members_of:
            found = None
        roles = self.crew.get("roles") or {}
        alone = self.seen(name, circle)  # the two logs below know a session by its name only
        line = (launched.get(name) or {}) if alone else {}
        starter = (e["starter_id"] or line.get("starter_session")) if worker else None
        prior = self.before(circle, "session", sid)
        facts = {
            "name": name,
            "role": None if e["role"] == "?" else e["role"],
            "member": found[0] if found else None,
            "crew_role": next(
                (r for r in crew_mod.ROLE_KEYS if found and roles.get(r) == found[0]), None
            ),
            "is_companion": bool(pin),
            "state": e["state"],
            "keys": e["keys"] or ([line["key"]] if line.get("key") else []),
            "waiting_on": e["waiting_on"],
            "blocked_kind": e["blocked_kind"],
            "said_at": e["said_at"],
            # only a session this circle sees: the id of another crew's would tell of it
            "started_by": starter if self.seen(starter, circle) else None,
        }
        doing = e["doing"]
        if self.board_gap and prior:  # what only the board tells stays as last read
            for field in ("keys", "waiting_on", "blocked_kind", "said_at"):
                facts[field] = facts[field] or prior["facts"][field]
            doing = prior["text"]["doing"]
        act = (activity.get(sid) or activity.get(name) or {}) if alone else {}
        self.waits(facts, act, circle)
        idle = facts["activity"] in ("idle", "idle-after-end")
        if idle and self.repo_gap and prior and prior["facts"]["activity"] in ("waiting:ci", None):
            facts["activity"] = None  # a wait on CI cannot be told from idle until GitHub is read
        facts["since"] = self.since(facts, act, e, prior)
        item = _item("session", sid, "sessions", facts, {"doing": doing}, facts["since"])
        self.add(circle, item)

    def notes(self) -> Path:
        state = crew_mod.state_dir(self.crew_path, self.crew)
        return crew_circle.folder(state) / crew_circle.SESSIONS

    def environment(self, sid: str, pid) -> dict:
        """What the session was started as (module docstring)."""
        found = start.env_values(pid)
        return crew_circle.noted_env(self.notes(), sid) if found is None else found

    def drop_notes(self, live: list) -> None:
        """The notes of sessions that are gone; none while a listing is unread."""
        if self.unread_listing:
            return
        there = {str(r.get("sessionId")) for r in live}
        for note in self.notes().glob("*.json"):
            with contextlib.suppress(OSError):
                old = time.time() - note.stat().st_mtime > NOTE_S
                if old and note.stem not in there:
                    note.unlink()

    def companion(self, sid: str, name: str, pid) -> tuple:
        """(the companion a session is pinned or bound to, the member it is by that or its name)."""
        pin = self.environment(sid, pid).get("WESIDE_COMPANION") or identity_cache.read_binding(
            sid
        )
        return pin, crew_mod.member(self.crew, pin or name)

    def read_running(self, live: list, roles: dict) -> None:
        """Whose sessions live, also those no document may name: they keep `running` from false."""
        for row in live:
            sid = str(row.get("sessionId") or "")
            if roles.get(sid) != "worker":
                name = str(row.get("name") or "")
                pin, found = self.companion(sid, name, row.get("pid"))
                if not found and not pin:  # `Bo (2)`, its pin not readable: maybe Bo's
                    found = crew_mod.member(self.crew, start.bare_name(name))
                self.live_members |= {found[0]} if found else set()

    def running(self, member: str, items: list) -> bool | None:
        """Module docstring § Whether a member's session runs."""
        if any(i["kind"] == "session" and i["facts"].get("member") == member for i in items):
            return True
        known = self.session_read and not self.unread_listing and member not in self.live_members
        return False if known else None

    def waits(self, facts: dict, act: dict, circle) -> None:
        """`activity` in the contract's words, `waiting_on` as a role key or a session's id."""
        kind, on = act.get("kind"), facts["waiting_on"]
        role = kind[len("waiting:") :] if (kind or "").startswith("waiting:") else None
        if role in crew_mod.ROLE_KEYS:
            facts["activity"], on = "waiting:role", on or role
        elif role == "human":  # an open question makes a wait the board line does not name
            facts["activity"], on = kind, on or role
        elif kind in ACTIVITIES:
            facts["activity"] = kind
        else:
            facts["activity"] = None
            if kind not in (None, "no-data"):
                self.log(f"activity {kind!r} is not in the contract; sent as none")
        if on and on not in (*crew_mod.ROLE_KEYS, "human"):
            sid = next(
                (e["session_id"] for e in self.view if on in (e["name"], e["session_id"])), None
            )
            on = sid if self.seen(on, circle) else None
        facts["waiting_on"] = on

    def since(self, facts: dict, act: dict, e: dict, prior: dict | None) -> str | None:
        """When the state began. A wait carries its own time. Else the activity's begin; where that
        lies before the two hours read, the time already known, else the oldest one the board
        and the process give: a line rewritten a minute ago did not start a three-hour state."""
        if e["waits"] or facts["state"] == "blocked":
            return e["since"]
        if prior and all(prior["facts"][f] == facts[f] for f in ("state", "activity")):
            return max(filter(None, (prior["facts"]["since"], act.get("since"))), default=None)
        if act.get("since"):
            return act["since"]
        if prior and prior["facts"]["state"] != facts["state"]:
            return self.now
        edge = iso(self.until - ACTIVITY_WINDOW) if act else None
        return min(filter(None, (e["since"], edge)), default=None)

    def read_workers(self) -> None:
        """Workers that died or hit a limit, by the rule of the command centre."""
        live = {r.get("sessionId") for r in crew_view.live_rows(self.rows)}
        records = worker_supervisor.status_records(
            # one that ended in one profile and runs on in another did not die
            [
                dict(r)
                for r in self.rows
                if worker_supervisor.lives(r) or r.get("sessionId") not in live
            ],
            None,
            worker_supervisor.projects_dir(),
            worker_supervisor.state_dir(),
            self.until.timestamp(),
        )
        for row in ci_state.worker_rows(records, self.until):
            # the row's own title carries the command that resumes it, with the worktree's path
            plain = {**row, "title": " ".join(row["classes"])}
            self.open_end(self.only_place(row["item"]), "red", plain, "sessions")

    # members, questions, open ends

    def read_brief(self) -> None:
        """The crew's brief, a source of its own where the crew file names one."""
        if self.home is None or crew_brief.named(self.crew) is None:
            return
        try:
            rows, warnings = crew_brief.read(self.crew_path, self.crew, self.until.date())
        except crew_brief.UnreadError as exc:
            self.log(f"brief: {exc}")
            self.brief_gap = exc.gap
            self.source(self.home, "brief", None, exc.gap)
            return
        for warning in warnings:
            self.log(f"brief: {warning}")
        self.source(self.home, "brief", self.now, None)
        for row in rows:
            key = f"{row['topic']}:{row['member'] or 'all'}:{row['line_no']}"
            at = f"{row['date']}T00:00:00Z"
            self.add(self.home, _item("brief", key, "brief", row, row, at))

    def read_member_states(self) -> str | None:
        folder = crew_mod.state_dir(self.crew_path, self.crew) / "member-state"
        if not folder.is_dir():
            return "missing"
        read = []
        for slug, entry in crew_mod.members(self.crew).items():
            path = folder / f"{slug}.json"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                text = data["text"]
                if not isinstance(text, str):
                    raise ValueError("no text")
            except FileNotFoundError:
                continue
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.log(f"{path}: not read ({type(exc).__name__})")
                return "failed"
            read.append((slug, entry, data))
        for slug, entry, data in read:
            circle = self.places.of(data.get("checkout"))
            if circle is UNKNOWN:
                self.keep("member_state", slug)
                continue
            facts = {"name": entry.get("name") or slug, "written_by": data.get("session_id")}
            at = stamp(data.get("written_at"))
            text = {"state_text": data["text"]}
            self.add(circle, _item("member_state", slug, "member_states", facts, text, at))
            if circle is not None:  # written for another circle since: this one keeps its text
                named = self.named()
                others = [c for c in self.prior if c != circle and c in named]
                self.keep("member_state", slug, others)
        return None

    def read_questions(self) -> None:
        lines: dict = {}
        answers: dict = {}
        for x in self.questions:
            lines.setdefault(x.get("id"), []).append(x)
        for x in self.answers:
            answers.setdefault(x.get("id"), []).append(x)
        oldest = iso(self.until - timedelta(days=CLOSED_DAYS))
        self.question_place: dict = {}  # number → (circle, its asker's name as shown)
        self.doubted_questions: set = set()
        for row in sorted(
            self.deliveries, key=lambda r: str(r.get("ts"))
        ):  # the newest one counts
            self.delivered[row.get("id"), row.get("answer_ts"), row.get("role")] = row
        for qid, asked, q in asked_questions(self.questions, self.board):
            mine = lines.get(qid, [])
            state, closed_at = self.question_state(qid, mine, answers.get(qid, []))
            asked_at = stamp(asked.get("ts") or q.get("ts") or q.get("since"))
            if state != "open" and (closed_at or asked_at or "") < oldest:
                continue
            key = question_key(qid, asked, q)
            circle = self.home
            if "checkout" in asked:
                circle = self.question_circle(asked, key)
                if circle is None and state == "open" and asked["checkout"] is None:
                    self.log(f"{qid}: nobody can tell where it was asked; in no circle")
            item = self.question(qid, key, q, state, asked_at, closed_at, circle)
            self.answered(item, answers.get(qid, []), q.get("session"), circle)
            if self.places.of(asked.get("checkout")) is UNKNOWN:
                item = self.in_doubt(qid, key, item, circle)
                if item is None:
                    continue
            self.question_place[qid] = circle, item["facts"]["session_name"]
            self.add(circle, item)

    def in_doubt(self, qid: str, key: str, item: dict, circle) -> dict | None:
        """The question as last sent, with today's `STATE` alone; None where it is in no document."""
        self.doubted_questions.add(qid)
        last = self.before(circle, "question", key)
        if last is None:
            return None
        kept = _again(last)
        kept["facts"].update({f: item["facts"][f] for f in STATE})
        return kept

    def question_circle(self, asked: dict, key: str):
        """The circle of the checkout it was asked in. A null one means that no listing named the
        asker then: one shortly after places it by its session, and that answer stays. Later the
        session may have been resumed elsewhere, so it tells nothing any more."""
        if asked["checkout"] is not None:
            return self.place(asked["checkout"], "question", key)
        had, at = self.had("question", key), fi.parse_ts(asked.get("ts"))
        late = at is None or self.until - at > LATE_PLACE
        return had if had is not None or late else self.only_place(asked.get("asked_in"))

    def question_state(self, qid, lines: list, answers: list) -> tuple:
        """(the contract's state, when it closed)."""
        status, item, _lines, _answers = boardlib.question_status(
            self.state, qid, self.board, (lines, answers)
        )
        closing = [a for a in answers if a.get("answer") in boardlib.CLOSING]
        gone = [x for x in lines if x.get("outcome") in boardlib.GONE]
        off = [x for x in lines if x.get("outcome") in boardlib.OFF_BOARD]
        if closing:
            kind = closing[0]["answer"]
            word = {"accept": "answered", "deny": "answered", "withdraw": "withdrawn"}
            return word.get(kind, "superseded"), stamp(closing[0].get("ts"))
        if gone:
            return status, stamp(gone[-1].get("ts"))
        if item is not None:
            return ("superseded" if item.get("obsolete") else "open"), None
        why = [x for x in off if x["outcome"] != "pruned"]
        if why:
            return "superseded", stamp(why[-1].get("ts"))
        return "withdrawn", stamp(off[-1].get("ts")) if off else None

    def question(self, qid, key, q: dict, state, asked_at, closed_at, circle) -> dict:
        ask = q.get("ask")
        if q.get("codex_finding") and isinstance(ask, str):
            with contextlib.suppress(KeyError):  # the reader's screen says it from the two fields
                ask = ask.removesuffix("\n" + boardlib._codex_line(q)) if ask else ask
        ref = open_ends._pr_ref(q.get("pr_url") or "")
        asker, name = q.get("asker_id"), q.get("session")
        place = self.where.get(asker) or self.where.get(name)
        # an ended asker is placed by the checkout it asked in; from before that was kept, by nothing
        shown = place == {circle} if place else bool(q.get("checkout") or q.get("asked_in"))
        kept = self.before(circle, "question", key)
        if self.session_gap and kept:
            asker, name, shown = kept["facts"]["session"], kept["facts"]["session_name"], True
        facts = {
            "question_id": qid,
            "session": asker if shown else None,
            "session_name": name if shown else None,
            "key": q.get("key"),
            "cause": q.get("cause"),
            "question_kind": q.get("kind"),
            "urgent": q.get("urgent") is True,
            "one_way": q.get("one_way") or None,
            "change_url": f"https://github.com/{ref.replace('#', '/pull/')}" if ref else None,
            "head": q.get("head"),
            "state": state,
            "asked_at": asked_at,
            "closed_at": closed_at,
        }
        text = {
            "ask": ask,
            "recommendation": q.get("recommendation"),
            "key_title": q.get("key_title"),
            "skipped_finding": q.get("codex_finding"),
            "skipped_finding_reason": q.get("codex_reason"),
        }
        return _item("question", key, "board", facts, text, closed_at or asked_at)

    def answered(self, item: dict, answers: list, asker, circle) -> None:
        """What became of the question's answer, whoever wrote it: the one that closed it, else the last."""
        # `stale_head`: a line of an older log, from when a yes counted for one head
        kinds = (*boardlib.DELIVERED_KINDS, "stale_head")
        known = [a for a in answers if a.get("answer") in kinds]
        closing = [a for a in known if a["answer"] in boardlib.CLOSING]
        line = closing[0] if closing else known[-1] if known else None
        if line is None:
            return
        # `board.py close-merged` wrote it: the change request ended, nobody answered. A yes that found
        # it merged has the `detail`.
        ended = line["answer"] in boardlib.PR_DONE.values() and not line.get("detail")
        facts = {
            "answer": line["answer"],
            "answered_at": stamp(line.get("answered_at") or line.get("ts")),
            "answered_via": None if ended else VIA.get(line.get("via")),
        }
        got = self.delivery(line, asker)
        if got:
            to, facts["delivered_as"], facts["delivered_at"] = got
            before = self.before(circle, *_key(item))
            was = before["facts"] if before else {}
            if was.get("delivered_at") == facts["delivered_at"] and "delivered_to" in was:
                facts["delivered_to"] = was["delivered_to"]  # it may have ended since
            elif to == asker:
                facts["delivered_to"] = item["facts"]["session_name"]
            else:
                facts["delivered_to"] = to if self.seen(to, circle) else None
        item["facts"].update({f: _clean(v, FACT_CHARS) for f, v in facts.items()})
        item["text"]["answer_text"] = _clean(line.get("quote"), TEXT_CHARS)

    def delivery(self, line: dict, asker) -> tuple | None:
        """(session, as whom, when) the answer reached a session that can act on it. The coordinator's
        or an owner's copy of an answer is no such session; the coordinator's own question is."""
        if asker and line.get("session") == asker:
            return asker, "asker", stamp(line.get("ts"))  # written in its own chat
        for role in ("asker", "starter", "route", "coordinator"):
            row = self.delivered.get((line.get("id"), line.get("ts"), role)) or {}
            if row.get("delivered") is True and (role != "coordinator" or row.get("to") == asker):
                as_whom = "asker" if role == "coordinator" else role
                return row.get("to"), as_whom, stamp(row.get("ts"))
        return None

    def read_open_ends(self) -> None:
        opened = open_ends.build(
            self.board_path, self.crew_path, self.crew, self.until, repos=self.repos
        )
        titles = self.titles()
        for found in opened["rows"]:
            row, source = found, "board"
            kind, item = row["kind"], row["item"]
            circle, rule = self.home, {}
            if kind == "question":
                circle, asker = self.question_place.get(item, (None, None))
                if item in self.doubted_questions:
                    for section in self.sections(row):
                        self.keep("open_end", item_key(f"{section}:question:{item}"), [circle])
                    continue
                row = {**row, "for": asker if row["for"] else None}
            elif kind == "wait":
                circle = self.only_place(item)
                lines = self.board.get("sessions") or []
                said = [x for x in lines if isinstance(x, dict) and x.get("name") == item]
                circle = circle if all(self.line_in(x, circle) for x in said) else None
            elif kind == "escalation":
                rec = self.escalations.get(item) or {}
                rule = {"rule": titles.named(rec.get("key"), row["title"])}
            elif kind == "story":
                source = "tickets" if row["source"] == "tickets" else "board"
            elif kind == "pr":
                repo = item.split("#", 1)[0]
                circle, source = self.repo_circle.get(repo), github(repo)
            for section in self.sections(row):
                self.open_end(circle, section, row, source, rule)

    @staticmethod
    def sections(row: dict) -> list:
        """The command centre's sections of a row; one both red and with the owner has two."""
        out = ["owner"] if row["holder"] == open_ends.OWNER else []
        out += ["red"] if row["red"] else []
        return out or ["waiting"]

    def open_end(self, circle, section: str, row: dict, source: str, rule=None) -> None:
        end = open_ends.END_KINDS[row["kind"]]
        words = (open_ends.OWNER, *crew_mod.ROLE_KEYS, *self.humans)

        def who(name):
            """The owner, a role, a human of the crew, or a session this circle sees."""
            name = (name or "").replace(" (no session)", "")
            return name if name in words or self.seen(name, circle) else None

        facts = {
            "section": section,
            "end_kind": end,
            "item": row["item"],
            "holder": who(row["holder"]),
            "for": row["for"] if end == "question" else who(row["for"]),
            "since": stamp(row["since"]),
            "red": row["red"],
        }
        item = _item(
            "open_end",
            f"{section}:{end}:{row['item']}",
            source,
            facts,
            {"title": row["title"]},
            facts["since"],
        )
        self.add(circle, {**item, **(rule or {})})

    # the documents

    def titles(self) -> Titles:
        return Titles(self.pattern(), self.tickets, self.prs)

    def assemble(self, circle) -> dict:
        prior = self.prior.get(circle) or {"sources": {}, "by_key": {}}
        sources = self.sources.get(circle, {})
        titles = self.titles()
        fresh = {_key(i): i for c, i in self.items if c == circle}
        # an open end of any source names who holds it, and only the board knows that
        no_board = not sources.get("board", {}).get("read")
        for key, item in prior["by_key"].items():
            source = sources.get(item["source"])
            kept = source is not None and (
                not source["read"] or (no_board and item["kind"] == "open_end")
            )
            if item["kind"] == "brief" and self.brief_gap:
                continue  # no line of a brief that cannot be read
            if key not in fresh and kept:
                fresh[key] = _again(item)
        decided: dict = {}
        for item in sorted(fresh.values(), key=lambda i: i["kind"] == "open_end"):  # last
            titles.hold(item, prior["by_key"].get(_key(item)), decided)
        for name, last in prior["sources"].items():
            if name not in sources and name not in LOAD_SOURCES:
                gone = last["collected_at"] if last["every_s"] == FAREWELL_S else self.now
                if self.until - fi.parse_ts(gone) < timedelta(seconds=FAREWELL_S):
                    farewell = {"collected_at": gone, "every_s": FAREWELL_S}
                    sources[name] = {**farewell, "read": True, "gap": None}
        items = [
            _dated(fresh[k], prior["by_key"].get(k), self.now)
            for k in sorted(fresh, key=lambda k: (k[0], k[1]))
        ]
        doc = {"sources": dict(sorted(sources.items())), "items": items}
        ours = circle in self.members_of
        if ours and self.crew is not None:
            roles = self.crew.get("roles") or {}
            every = {roles.get(role) for role in ORDERS_EVERY}
            doc["members"] = [
                {
                    "key": slug,
                    "name": _clean(entry.get("name") or slug, FACT_CHARS),
                    "running": self.running(slug, items),
                    "order_reach": "all"
                    if slug in every
                    else _clean(entry.get("components") or [], FACT_CHARS),
                    **self.may_wish(slug, circle),
                }
                for slug, entry in crew_mod.members(self.crew).items()
            ]
        board = (self.crew or {}).get("board") or {}
        doc["settings"] = {
            "work_item_url": board.get("work_item_url") if ours else None,
            "change_word": board.get("change_word") if ours else None,
        }
        doc["without_circle"] = self.without
        doc["load"] = self.load if circle == self.home else None
        return doc


def build(cwd: Path, until: datetime, prior: dict, log, *, agents=None, cache=None) -> dict:
    """`{circle: document body}` for the crew of `cwd`; `{}` where no circle is named."""
    try:
        found = crew_file(cwd)
        if found is None:
            raise DocumentError(f"no crew in {cwd}")
        # without the home circle nothing can be placed: the documents stay as they are
        home = crew_circle.circle_of(found.parent.parent)
    except crew_circle.CircleUnreadableError as exc:
        raise DocumentError(str(exc)) from None
    try:
        crew = crew_mod.load(found)
    except crew_mod.CrewError as exc:
        log(str(exc))
        crew = None
    run = Run(found, crew, home, until, log, prior, agents, cache or ci_source.CACHE)
    if crew is None:  # nobody can be told apart: every source stays as last read, no `members`
        run.tickets, run.prs, run.crew = {}, {}, {}
        for circle, last in prior.items():
            for name, source in last["sources"].items():
                run.source(circle, name, None, "failed", source["every_s"])
        docs = {c: run.assemble(c) for c in prior}
        for circle, doc in docs.items():
            doc.pop("members", None)
            doc["settings"] = prior[circle]["settings"]
            doc["without_circle"] = prior[circle]["without_circle"]
            doc["load"] = prior[circle].get("load")  # null would say that there is no command
            # no `commands`, no `message_to`: weside keeps the last offer, as the carrier leaves out what is not there
    else:
        run.read()
        docs = {c: run.assemble(c) for c in sorted(run.circles())}
        place = crew_commands.place_of(found, crew)
        for circle, doc in docs.items():  # a circle only a session names is no part of this crew
            ours = circle in run.members_of
            doc["commands"] = (
                crew_commands.offer(place, doc["items"], circle == home) if ours else []
            )
            doc["message_to"] = crew_commands.message_to(place) if circle == home else None
            for member in doc.get("members") or []:
                member["ask_state"] = crew_commands.ask_state(
                    member, doc["items"], place, time.time()
                )
    return docs


# --- files -------------------------------------------------------------------------------------


def document_id() -> str:
    """This machine's id (module docstring), made on the first call ever."""
    path = Path.home() / ".weside" / "crew" / "document_id"
    for _ in range(2):
        try:
            value = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, tmp = tempfile.mkstemp(prefix=".document_id.", dir=str(path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(uuid.uuid4().hex + "\n")
                with contextlib.suppress(FileExistsError):  # another process was first: its id
                    os.link(tmp, path)
            finally:
                os.unlink(tmp)
            continue
        except (OSError, UnicodeDecodeError) as exc:
            raise DocumentError(
                f"{path}: not read ({type(exc).__name__}); no new id made"
            ) from None
        if not ID.fullmatch(value):
            raise DocumentError(f"{path}: holds no id; no new id made")
        return value
    raise DocumentError(f"{path}: gone while it was read")


def read_prior(folder: Path, log) -> dict:
    """`{circle: the last document, its items by key}` of the documents in `folder`."""
    out = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        found = CIRCLE_FILE.fullmatch(path.name)
        if not found:
            continue
        doc: dict = {}
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if doc.get("schema_version") != SCHEMA_VERSION:
                raise ValueError(f"schema_version {doc.get('schema_version')}")
            by_key = {_key(i): i for i in doc["items"] if i["kind"] in FACTS}
            out[int(found.group(1))] = {**doc, "by_key": by_key}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log(f"{path.name}: the last document is not read ({exc}); written anew")
            empty = {"sources": {}, "by_key": {}, "settings": {}, "without_circle": 0}
            out[int(found.group(1))] = empty
    return out


def _content(doc: dict) -> dict:
    """What a revision counts: everything but when each source was last read, the load, and what
    the machine offers, whose counts move with every session that begins to work."""
    own = {n: s for n, s in doc["sources"].items() if n not in LOAD_SOURCES}
    sources = {n: {**s, "collected_at": None} for n, s in own.items()}
    same = ("items", "members", "settings", "without_circle", "command_reach", "message_to")
    return {"sources": sources, **{k: doc.get(k) for k in same}}


def save(folder: Path, circle: int, body: dict, prior: dict | None, machine: str) -> Path:
    last = prior.get("revision") if prior else None
    revision = last or 0
    if not last or _content(prior) != _content(body):
        revision += 1
    doc = {
        "schema_version": SCHEMA_VERSION,
        "document_id": machine,
        "revision": revision,
        **body,
    }
    return replace(folder / f"{circle}.json", doc)


def replace(target: Path, doc: dict) -> Path:
    """`target` whole and private, through a temp file beside it."""
    folder = target.parent
    fd, tmp = tempfile.mkstemp(
        prefix=f".{target.name}.", dir=str(folder)
    )  # mode 600 from the start
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target


@contextlib.contextmanager
def lock(folder: Path):
    """The collector's lock; `DocumentError` while another one holds it."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(str(folder / crew_circle.LOCK), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        for left in range(LOCK_TRIES, -1, -1):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if not left:
                    raise DocumentError("another collector runs on this machine") from None
                time.sleep(0.1)  # `crew_circle.collector_runs` holds it for a moment to look
        yield
    finally:
        os.close(fd)


def write(folder: Path, cwd: Path, until: datetime, log, **sources) -> list:
    """One run: every document read, built and replaced; the files written."""
    prior = read_prior(folder, log)
    docs = build(cwd, until, prior, log, **sources)
    if not docs:
        return []
    for (
        circle,
        doc,
    ) in docs.items():  # from the collector's own folder: a broken crew file names none
        doc["command_reach"] = crew_commands.reach(folder, circle, until.timestamp())
    machine = document_id()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return [save(folder, c, body, prior.get(c), machine) for c, body in docs.items()]


def crew_file(cwd: Path) -> Path | None:
    """The crew file of `cwd`, None without one; `DocumentError` where it cannot be told."""
    answer = crew_lookup.lookup(crew_lookup.checkout_of(cwd))
    if answer.kind == crew_lookup.UNKNOWN:
        raise DocumentError(f"the crew cannot be told: {answer.why}")
    return answer.path


def _crew(cwd: Path) -> tuple:
    """(crew file, crew); (None, None) without one. A broken file is an error, never "no crew":
    the default state directory may be another crew's."""
    try:
        path = crew_file(cwd)
        return path, crew_mod.load(path) if path else None
    except crew_mod.CrewError as exc:
        raise DocumentError(str(exc)) from None


def _folder(cwd: Path) -> Path:
    return crew_circle.folder(crew_mod.state_dir(*_crew(cwd)))


def _watch(cwd: Path) -> tuple:
    """(the board file, the folder of the state texts, the documents' folder): a change there, in the
    answers and their deliveries beside the board, in the ticket snapshot, in the access of a wish
    or in a command's run does not wait a minute."""
    path, crew = _crew(cwd)
    state = crew_mod.state_dir(path, crew)
    return crew_mod.board_file(path, crew), state / "member-state", crew_circle.folder(state)


def _marks(board: Path, texts: Path, folder: Path) -> tuple:
    out = []
    state = boardlib.StateDir(board)
    logs = [state.answers_path, state.deliveries_path]
    for f in [
        board,
        load_target.path(),
        *logs,
        *crew_commands.marks(folder),
        ticket_snapshot.path_for(board),
        folder / crew_wishes.STATE,
        *(sorted(texts.glob("*.json")) if texts.is_dir() else []),
    ]:
        with contextlib.suppress(OSError):
            out.append((str(f), f.stat().st_mtime_ns))
    return tuple(out)


def _installed() -> list:
    return plugin_install.versions()


def measure(cwd: Path, log) -> None:
    """The crew's load into its result file, for a home circle only: elsewhere nobody reads it."""
    try:
        path, _ = _crew(cwd)
        if path and crew_circle.circle_of(path.parent.parent) is not None:
            limits.measure(path)
    except (DocumentError, crew_circle.CircleUnreadableError):
        pass  # `write` says so
    except Exception as exc:  # a thread of the loop: the next one tries again
        log(f"load: {type(exc).__name__}")


@contextlib.contextmanager
def measuring(cwd: Path, log):
    """Gives `start`: one measurement beside the caller, none while one runs. At the end the last
    one is waited for, up to the command's own time limit, since only it can end its command."""
    threads: list = []

    def start_one() -> None:
        if not threads or not threads[-1].is_alive():
            threads[:] = [threading.Thread(target=measure, args=(cwd, log), daemon=True)]
            threads[0].start()

    try:
        yield start_one
    finally:
        for thread in threads:
            thread.join(limits.TIMEOUT_S + 2)


def home_circle(cwd: Path) -> int | None:
    """The circle the crew's own repo names, None when it names none; raises when not told."""
    path, _ = _crew(cwd)
    return crew_circle.circle_of(path.parent.parent) if path else None


def enter(cwd: Path, log) -> None:
    """The crew's main checkout into the directory of main repos, or its other repos have no crew
    until a session starts in it."""
    path, _ = _crew(cwd)
    try:
        if path:
            crew_lookup.enter(path.parent.parent)
    except OSError as exc:
        log(f"{crew_lookup.DIRECTORY}: not written ({type(exc).__name__})")


def takes_target(cwd: Path) -> bool | None:
    """Whether the crew takes a load target: no without a limits command or when its last good run
    printed no safe limits; None while nobody can tell."""
    try:
        path, _ = _crew(cwd)
    except DocumentError:
        return None
    found = limits.last(path) if path else {"off": True}
    if found == {"off": True}:
        return False
    if found is None or "at" not in found:
        return None
    if found.get("safe"):
        return True
    return False if "printed" in found else None


def loop(cwd: Path) -> int:
    import crew_answers  # noqa: PLC0415  (it computes a question's key with this file)

    log, begun, folder = Log(), _installed(), _folder(cwd)
    commands = crew_commands.Commands(folder, cwd, log)
    applier = crew_answers.Applier(
        folder,
        log,
        home=lambda: home_circle(cwd),
        takes=lambda: takes_target(cwd),
        commands=commands,
        wishes=crew_wishes.Wishes(commands),
    )
    looked = -math.inf  # at the poller
    watch = _watch(cwd)
    with lock(folder), measuring(cwd, log) as measure_beside:
        enter(cwd, log)
        while _installed() == begun:
            at = time.monotonic()
            measure_beside()
            with contextlib.suppress(DocumentError):  # a broken crew file: `write` says so
                if _folder(cwd) != folder:
                    print("crew_document: the state directory changed, ending", file=sys.stderr)
                    return 0
                watch = _watch(cwd)
            seen = _marks(*watch)
            try:
                write(folder, cwd, datetime.now(timezone.utc), log)
            except Exception as exc:  # one bad run must not end the ones after it
                log(str(exc) if isinstance(exc, DocumentError) else f"{type(exc).__name__}: {exc}")
            if at - looked >= EVERY_S:
                looked = at
                try:
                    crew_commands.keep_poller(commands.place(), log)
                except Exception as exc:  # a broken crew file is `write`'s to say
                    log(f"poller: {type(exc).__name__}")
            log.turn()
            while time.monotonic() - at < EVERY_S and _installed() == begun:
                time.sleep(POLL_S)
                try:
                    applier.turn(watch[0])
                except Exception as exc:  # nor may one bad entry; its content is in no message
                    log(f"entries: {type(exc).__name__}")
                if time.monotonic() - at >= SETTLE_S and _marks(*watch) != seen:
                    break
    print("crew_document: the installed plugin changed, ending", file=sys.stderr)
    return 0


def once(cwd: Path) -> int:
    log, folder = Log(), _folder(cwd)
    held = lock(folder) if folder.is_dir() else contextlib.nullcontext()
    with held:
        enter(cwd, log)
        measure(cwd, log)
        files = write(folder, cwd, datetime.now(timezone.utc), log)
    for path in files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        print(f"{path}: revision {doc['revision']}, {len(doc['items'])} items")
    if not files:
        print("the crew's main repo names no circle; nothing written")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="crew_document.py", description=__doc__.split("\n")[0])
    p.add_argument("verb", choices=("once", "loop"))
    p.add_argument("--from", dest="start", default=".")
    args = p.parse_args(argv)
    cwd = Path(args.start).resolve()
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        del os.environ[name]  # started from a git hook, every repo asked would answer for that one
    try:
        return once(cwd) if args.verb == "once" else loop(cwd)
    except DocumentError as exc:
        print(f"crew_document: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
