#!/usr/bin/env python3
"""The crew document: what one weside circle sees of this machine, in one local file per circle.

Usage:
  crew_document.py once [--from DIR]     write the documents now (3: another collector holds the lock)
  crew_document.py loop [--from DIR]     the collector: every minute, and within seconds of a change of
                                         the board file or of a member's state text

It serves the crew of `--from` (default the cwd) and writes `<state dir>/crew/<circle id>.json`, whole
and mode 600 (docs/board.md § The crew in weside: the files and their fields). It sends nothing and
asks no network: the `weside` CLI carries the file out. Until a repo of the crew or of a live session
names a circle (`crew_circle.py`) nothing is written, not even the machine's id.

What may leave the machine is decided here, twice, and nowhere else:
- **By circle.** Each session, question, state text, change request and open end goes into the
  document of the circle its repo names, and into no other. No circle: it is in none, only counted
  (sessions, `without_circle`). A repo that declares another crew is never read into this one's,
  whatever circle it names. A place that cannot be told right now (a config half written, a folder
  gone) keeps the circle the item had in the last document; without one it is in none. Tickets,
  escalations, the main verdict and a question asked before `board.py` wrote its place belong to
  the circle of the repo that holds the crew file.
- **By field.** `FACTS` and `TEXT` are the contract's fields per kind; `_item` drops every other one,
  then `redact` runs over every string. Paths, host names, models, versions and an error's own
  sentence have no field; that sentence goes to stderr.

**Titles.** The label `security` on a ticket or a change request takes its title out of every title
field and what wakes it with it (`title_withheld`). A change request takes the rule of each ticket its
title or branch names as well, a question and an open end that of what they name. Not known counts
as yes, unless the last document already knew better. A question's own `ask` and
`recommendation` stay: the owner decides on them.

**Honest times.** `written_at` is when an item last changed, found by comparing with the last document,
never when it was last looked at: that is its source's `collected_at`. `said_at` alone is no change.

**A source fails alone.** One that was not read says `read: false` with a code (`failed`, `stale`,
`missing`), keeps its last `collected_at`, and its items stay as last read. A source that is no longer
there (a repo dropped) stands for `FAREWELL_S` as read and empty, so a carrier that was down
still learns that its items are gone. GitHub is never asked here: the open PRs are what the
command centre's one reader left in its cache (`zentrale.load_slow`).

**The machine's id** (`document_id`) is one random value in `~/.weside/crew/document_id`, made once.
A file that cannot be read is an error naming it, never a reason for a new id: weside would refuse
the new one until someone moves the board.

The loop ends by itself (exit 0) when the installed plugin changed; its launcher starts the new one.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import board as boardlib  # noqa: E402
import ci_source  # noqa: E402
import ci_state  # noqa: E402
import crew as crew_mod  # noqa: E402
import crew_circle  # noqa: E402
import crew_view  # noqa: E402
import flow_intervals as fi  # noqa: E402
import flow_report as fr  # noqa: E402
import gh_source  # noqa: E402
import identity_cache  # noqa: E402
import open_ends  # noqa: E402
import plugin_install  # noqa: E402
import start  # noqa: E402
import ticket_snapshot  # noqa: E402
import worker_launch  # noqa: E402
import worker_supervisor  # noqa: E402
import zentrale  # noqa: E402
from redaction import redact  # noqa: E402

SCHEMA_VERSION = 1
FACTS = {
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
    ),
}
TEXT = {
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
# open_ends' kinds in the contract's words; an unknown one refuses the whole batch in weside
END_KINDS = {
    "question": "question",
    "wait": "session",
    "escalation": "escalation",
    "story": "work_item",
    "pr": "change_request",
    "worker": "worker",
    "main": "main",
}
CHECKS = {"pass": "green", "fail": "red", "pending": "running"}
SECURITY = ticket_snapshot.SECURITY
EVERY_S = 60
POLL_S = 2
SETTLE_S = 5  # a burst of board writes is one document
CLOSED_DAYS = 30
FAREWELL_S = 86400
ACTIVITY_WINDOW = timedelta(hours=2)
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

    def __init__(self, crew_path: Path, log):
        self.crew_path = crew_path.resolve()
        self.log = log
        self.known: dict = {}
        self.crew = None

    def _foreign(self, checkout: Path) -> bool:
        try:
            found = crew_mod.find(checkout)
        except crew_mod.CrewError:
            return True
        if found is None or found.resolve() == self.crew_path:
            return False
        self.crew = self.crew or crew_mod.crew_id(self.crew_path)
        return crew_mod.crew_id(found) != self.crew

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
        try:
            circle = crew_circle.circle_of(folder)
        except crew_circle.CircleUnreadableError as exc:
            self.log(str(exc))
            return UNKNOWN
        if circle is None or self._foreign(crew_circle.checkout_of(folder)):
            return None
        return circle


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


def _item(kind: str, key: str, source: str, facts: dict, text: dict, at=None) -> dict:
    """One item with the contract's fields and no other. `at` is the source's own time of the value,
    replaced by `_dated`."""
    return {
        "kind": kind,
        "key": str(key)[:KEY_CHARS],
        "source": source,
        "written_at": at,
        "facts": {f: _clean(facts.get(f), FACT_CHARS) for f in FACTS[kind]},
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

    def __init__(self, pattern: str, tickets: dict, prs: dict, prior: dict):
        self.pattern, self.tickets, self.prs, self.prior = pattern, tickets, prs, prior

    def keys(self, title, branch=None) -> list:
        """The ticket keys a title and a branch name. A branch may write them in lower case, where
        `phase-2` looks like one too: there the first counts, and each one the snapshot knows."""
        found = re.findall(self.pattern, str(title or "")) + re.findall(self.pattern, branch or "")
        small = [k.upper() for k in re.findall(self.pattern, branch or "", re.IGNORECASE)]
        found += [k for i, k in enumerate(small) if k in self.tickets or (i == 0 and not found)]
        return list(dict.fromkeys(found))

    def _before(self, kind: str, key: str) -> bool | None:
        item = self.prior.get((kind, key))
        return item["facts"].get("title_withheld") if item else None

    def story(self, key: str) -> bool | None:
        labelled = [r["security"] for r in self.tickets.get(key, []) if "security" in r]
        return any(labelled) if labelled else self._before("work_item", key)

    def change(self, ref: str) -> bool | None:
        pr = self.prs.get(ref)
        if pr is None:
            return self._before("change_request", ref)
        nodes = (pr.get("labels") or {}).get("nodes")
        own = (
            any(str((n or {}).get("name")).casefold() == SECURITY for n in nodes)
            if isinstance(nodes, list)
            else None
        )
        return self.any(own, *map(self.story, self.keys(pr.get("title"), pr.get("headRefName"))))

    @staticmethod
    def any(*of) -> bool | None:
        return True if True in of else None if None in of else False

    def of(self, item: dict, questions: dict) -> bool | None:
        """The rule for one finished item, by what it names; `questions`: number → its own rule."""
        facts = item["facts"]
        if item["kind"] == "work_item":
            return self.story(item["key"])
        if item["kind"] == "change_request":
            return self.change(item["key"])
        if item["kind"] == "question":
            ref = open_ends._pr_ref(facts["change_url"]) if facts["change_url"] else None
            keys = self.keys(facts["key"])
            return self.any(*map(self.story, keys), *([self.change(ref)] if ref else []))
        by_end = {
            "work_item": self.story,
            "change_request": self.change,
            "question": questions.get,
            "escalation": lambda _item: None,  # its keys stand in the log alone: `read_open_ends`
        }
        return by_end.get(facts["end_kind"], lambda _item: False)(facts["item"])

    def hold(self, item: dict, prior: dict | None, questions: dict) -> None:
        """Sets `title_withheld` on `item` and empties its titles. `rule` is one its reader found."""
        if item["kind"] not in TITLES:
            return
        rule = item.pop("rule") if "rule" in item else self.of(item, questions)
        if rule is None:
            rule = prior["facts"]["title_withheld"] is not False if prior else True
        item["facts"]["title_withheld"] = rule
        if rule:
            item["text"].update(dict.fromkeys(TITLES[item["kind"]]))


# --- one run -----------------------------------------------------------------------------------


class Run:
    """Reads every source once and sorts its items by circle."""

    def __init__(self, crew_path, crew, home, until, log, prior, agents, cache):
        self.crew_path, self.crew, self.home, self.until = crew_path, crew, home, until
        self.log, self.prior, self.agents, self.cache = log, prior, agents, cache
        self.now = iso(until)
        self.places = Places(crew_path, log)
        self.items: list = []  # (circle, item)
        self.sources: dict = {}  # circle → {name: source}
        self.without = 0
        self.members_of = {home}  # circles a repo of the crew names
        self.board: dict = {}
        self.view: list = []
        self.circle_of_session: dict = {}  # name and id → circle or None

    # placing

    def before(self, circle, kind: str, key: str) -> dict | None:
        return self.prior.get(circle, {}).get("by_key", {}).get((kind, key))

    def place(self, folder, kind: str, key: str):
        """The circle of `folder`; where it cannot be told, the one the item had."""
        circle = self.places.of(folder)
        if circle is UNKNOWN:
            return next((c for c in self.prior if self.before(c, kind, key)), None)
        return circle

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
            "read": gap is None,
            "gap": gap,
        }

    def every(self, name: str, gap: str | None) -> None:
        """A source every document has."""
        for circle in self.circles():
            self.source(circle, name, None if gap else self.now, gap)

    def circles(self) -> set:
        """The circles that get a document: named by the crew's repos, by a live session's, or
        written before."""
        named = {c for c in self.circle_of_session.values() if c is not None}
        return (self.members_of | named | set(self.prior)) - {None}

    # reading

    def read(self) -> None:
        self.roots = [crew_circle.checkout_of(self.crew_path.parent.parent)]
        for slug in crew_mod.members(self.crew):
            for _dotted, _value, path in crew_mod._member_places(self.crew_path, self.crew, slug):
                if path.is_dir() and path not in self.roots:
                    self.roots.append(path)
        self.members_of |= {self.places.of(str(r)) for r in self.roots} - {UNKNOWN, None}
        board_gap = self.read_board()
        self.read_tickets()
        self.read_github()
        session_gap = self.read_sessions(board_gap)
        self.every("board", board_gap)
        self.every("sessions", session_gap)
        self.every("member_states", self.read_member_states())
        if not board_gap:
            self.read_questions()
            self.read_open_ends()
        if not session_gap:
            self.read_workers()

    def read_board(self) -> str | None:
        self.board_path = crew_mod.board_file(self.crew_path, self.crew)
        self.state = boardlib.StateDir(self.board_path)
        self.transitions, self.questions, self.answers = {}, [], []
        if not self.board_path.is_file():
            self.log(f"board: not found ({self.board_path})")
            return "missing"
        try:
            self.board = self.state.board()
            self.transitions = self.state.last_rows()
            self.questions, self.answers = self.state.questions(), self.state.answers()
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

    def work_items(self, source: str, records: dict, epics: set) -> None:
        for key, rec in records.items():
            state = boardlib.state_of_status(self.crew, rec["status"])
            if state is None:
                self.log(f"{key}: status {rec['status']!r} is no state of board.states; left out")
                continue
            last = self.transitions.get(key) or {}
            wakes = last.get("reopen") if last.get("to") == state == "on_hold" else None
            facts = {
                "state": state,
                "epic": rec.get("epic"),
                "is_epic": key in epics,
                "owners": [self.owner(o) for o in rec.get("owners") or []],
                "components": rec.get("components") or [],
                "priority": rec.get("priority"),
            }
            text = {"title": rec.get("summary"), "wakes_on": wakes}
            self.add(self.home, _item("work_item", key, source, facts, text, rec.get("updated")))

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
        self.prs, self.repos, self.repo_circle = {}, [], {}
        for repo in gh_source.repos_of(self.crew_path, self.crew):
            name = github(repo)
            circle = self.repo_place(repo, name)
            doc = cached.get(repo)
            if circle is UNKNOWN:
                self.log(f"{name}: no checkout on this machine, circle not known; left out")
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
            self.source(circle, name, iso(at), gap, every_s)
            if not gap:
                self.repos.append(doc)
                for number, pr in doc["prs"].items():
                    self.change_request(circle, name, doc, number, pr)
        self.read_main(slow.get("main"), limit, every_s)

    def repo_place(self, repo: str, source: str):
        """The circle of the repo's checkout here: one of the crew's, else the folder of its name
        beside the crew's repo or the one around it. UNKNOWN without one, unless the last document
        had the source."""
        around = self.roots[0].parent
        for root in [*self.roots, around / repo.split("/", 1)[1], around]:
            if not root.is_dir():
                continue
            if fr.norm_slug(fr.git(root, "remote", "get-url", "origin")) == repo:
                circle = self.places.of(str(root))
                if circle is not UNKNOWN:
                    return circle
        return next((c for c in self.prior if source in self.prior[c]["sources"]), UNKNOWN)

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
            "keys": Titles(self.pattern(), self.tickets, {}, {}).keys(title, branch),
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
        gap = None if main["state"] in ("green", "red") else "failed"
        if gap:
            self.log(str(main.get("line")))
        elif at is None or self.until - at > limit:
            gap = "stale"
        self.source(self.home, "main", iso(at), gap, every_s)
        if main["state"] == "red" and not gap:
            row = zentrale._row("main", "main", main["line"], "main", self.until)
            self.open_end(self.home, "red", {**row, "holder": "", "since": "unknown"}, "main")

    # sessions

    def read_sessions(self, board_gap) -> str | None:
        try:
            rows = worker_launch.sessions() if self.agents is None else self.agents
        except worker_launch.LaunchError as exc:
            self.log(f"sessions: not read ({exc})")
            return "failed"
        self.rows = [dict(r) for r in rows if isinstance(r, dict)]
        live = crew_view.live_rows(self.rows)
        self.view = [
            e
            for e in crew_view.document(
                rows=live, board=self.board_path, now=self.until.timestamp()
            )["sessions"]
            if e["session_id"]
        ]
        for e in self.view:
            circle = self.place(e["cwd"], "session", e["session_id"])
            if circle is None and self.places.of(e["cwd"]) is UNKNOWN:
                self.log(f"session {e['name']}: its folder tells no circle; left out")
            if circle is None and not self.other_crew(e["cwd"]):
                self.without += 1
            self.circle_of_session[e["session_id"]] = self.circle_of_session[e["name"]] = circle
        pids = {str(r.get("sessionId")): r.get("pid") for r in live}
        launched = self.launched()
        activity = self.activity()
        for e in self.view:
            circle = self.circle_of_session[e["session_id"]]
            if circle is not None:
                self.session(circle, e, pids, launched, activity, board_gap)
        return None

    def other_crew(self, cwd) -> bool:
        """A session in another crew's repo is not one of ours that lacks a circle."""
        return (
            bool(cwd) and Path(cwd).is_dir() and self.places._foreign(crew_circle.checkout_of(cwd))
        )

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

    def session(self, circle, e: dict, pids: dict, launched: dict, activity: dict, board_gap):
        sid, name = e["session_id"], e["name"]
        worker = e["role"] == "worker"
        pin = None if worker else start.companion_pin(pids.get(sid))
        pin = pin or (None if worker else identity_cache.read_binding(sid))
        found = None if worker else crew_mod.member(self.crew, pin or name)
        if circle not in self.members_of:
            found = None
        roles = self.crew.get("roles") or {}
        line = launched.get(name) or {}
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
            "started_by": starter if self.circle_of_session.get(starter) == circle else None,
        }
        doing = e["doing"]
        if board_gap and prior:  # what only the board tells stays as last read
            for field in ("keys", "waiting_on", "blocked_kind", "said_at"):
                facts[field] = facts[field] or prior["facts"][field]
            doing = prior["text"]["doing"]
        act = activity.get(sid) or activity.get(name) or {}
        self.waits(facts, act, circle)
        facts["since"] = self.since(facts, act, e, prior)
        item = _item("session", sid, "sessions", facts, {"doing": doing}, facts["since"])
        self.add(circle, item)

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
            on = sid if self.circle_of_session.get(sid) == circle else None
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
        records = worker_supervisor.status_records(
            [dict(r) for r in self.rows],
            None,
            worker_supervisor.projects_dir(),
            worker_supervisor.state_dir(),
            self.until.timestamp(),
        )
        folders = {str(r.get("name")): r.get("cwd") for r in self.rows}
        for row in ci_state.worker_rows(records, self.until):
            circle = self.place(folders.get(row["item"]), "open_end", f"red:worker:{row['item']}")
            self.open_end(circle, "red", {**row, "source": "sessions"}, "sessions")

    # members, questions, open ends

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
            circle = self.place(data.get("checkout"), "member_state", slug)
            facts = {"name": entry.get("name") or slug, "written_by": data.get("session_id")}
            at = stamp(data.get("written_at"))
            text = {"state_text": data["text"]}
            self.add(circle, _item("member_state", slug, "member_states", facts, text, at))
            for other in self.prior:  # written for another circle since: this one keeps its text
                kept = self.before(other, "member_state", slug)
                if kept and other != circle:
                    self.add(other, kept)
        return None

    def read_questions(self) -> None:
        lines: dict = {}
        answers: dict = {}
        for x in self.questions:
            lines.setdefault(x.get("id"), []).append(x)
        for x in self.answers:
            answers.setdefault(x.get("id"), []).append(x)
        queue = {
            q["id"]: q
            for q in self.board.get("owner_queue") or []
            if isinstance(q, dict) and isinstance(q.get("id"), str)
        }
        crew_id = crew_mod.crew_id(self.crew_path)
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", crew_id):  # without an origin it is a path
            crew_id = hashlib.sha256(crew_id.encode()).hexdigest()[:16]
        oldest = iso(self.until - timedelta(days=CLOSED_DAYS))
        self.question_place: dict = {}
        posted = [
            qid for qid, xs in lines.items() if any(x.get("outcome") == "posted" for x in xs)
        ]
        for qid in dict.fromkeys([*posted, *queue]):
            mine = lines.get(qid, [])
            asked = next((x for x in mine if x.get("outcome") == "posted"), {})
            q = {**asked, **queue.get(qid, {})}
            state, closed_at = self.question_state(qid, mine, answers.get(qid, []))
            asked_at = stamp(asked.get("ts") or q.get("ts") or q.get("since"))
            if state != "open" and (closed_at or asked_at or "") < oldest:
                continue
            own = (
                asked.get("uid")
                or hashlib.sha256(
                    f"{qid} {asked.get('ts') or q.get('ts') or q.get('since')}".encode()
                ).hexdigest()[:32]
            )
            key = f"{crew_id}:{own}"
            circle = self.home
            if asked.get("checkout"):
                circle = self.place(asked["checkout"], "question", key)
            self.question_place[qid] = circle
            self.add(circle, self.question(qid, key, q, state, asked_at, closed_at, circle))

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
        elsewhere = {self.circle_of_session.get(x, circle) for x in (asker, name)} - {circle}
        facts = {
            "question_id": qid,
            "session": None if elsewhere else asker,
            "session_name": None if elsewhere else name,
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

    def read_open_ends(self) -> None:
        opened = open_ends.build(
            self.board_path, self.crew_path, self.crew, self.until, repos=self.repos
        )
        folders = {
            x.get("name"): x.get("cwd")
            for x in self.board.get("sessions") or []
            if isinstance(x, dict)
        }
        records = boardlib.fold_escalations(self.state.escalations())
        titles = self.titles(self.home)
        for row in opened["rows"]:
            kind, item, source = row["kind"], row["item"], "board"
            circle, rule = self.home, {}
            if kind == "question":
                circle = self.question_place.get(item, self.home)
            elif kind == "wait":
                circle = self.circle_of_session.get(item)
                if item not in self.circle_of_session:
                    circle = self.place(folders.get(item), "open_end", f"waiting:session:{item}")
            elif kind == "escalation":
                rec = records.get(item) or {}
                names = titles.keys(f"{rec.get('key')} {row['title']}")
                rule = {"rule": titles.any(*map(titles.story, names))}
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
        def who(name):
            """A name, unless it is a session this circle does not see."""
            if not name or name == open_ends.NO_HOLDER:
                return None
            name = name.replace(" (no session)", "")
            return name if self.circle_of_session.get(name, circle) == circle else None

        end = END_KINDS[row["kind"]]
        facts = {
            "section": section,
            "end_kind": end,
            "item": row["item"],
            "holder": who(row["holder"]),
            "for": who(row["for"]),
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

    def titles(self, circle) -> Titles:
        prior = {**self.prior.get(self.home, {}).get("by_key", {})}
        prior.update(self.prior.get(circle, {}).get("by_key", {}))
        return Titles(self.pattern(), self.tickets, self.prs, prior)

    def assemble(self, circle) -> dict:
        prior = self.prior.get(circle) or {"sources": {}, "by_key": {}}
        sources = self.sources.get(circle, {})
        titles = self.titles(circle)
        fresh = {_key(i): i for c, i in self.items if c == circle}
        # an open end of any source names who holds it, and only the board knows that
        no_board = not sources.get("board", {}).get("read")
        for key, item in prior["by_key"].items():
            source = sources.get(item["source"])
            kept = source is not None and (
                not source["read"] or (no_board and item["kind"] == "open_end")
            )
            if key not in fresh and kept:
                fresh[key] = _item(*key, item["source"], item["facts"], item["text"])
                fresh[key]["written_at"] = item["written_at"]
        questions = {}
        for item in sorted(fresh.values(), key=lambda i: i["kind"] != "question"):
            before = prior["by_key"].get(_key(item))
            titles.hold(item, before, questions)
            if item["kind"] == "question":
                questions[item["facts"]["question_id"]] = item["facts"]["title_withheld"]
        for name, last in prior["sources"].items():
            if name not in sources:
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
            doc["members"] = [
                {"key": slug, "name": _clean(entry.get("name") or slug, FACT_CHARS)}
                for slug, entry in crew_mod.members(self.crew).items()
            ]
        board = (self.crew or {}).get("board") or {}
        doc["settings"] = {
            "work_item_url": board.get("work_item_url") if ours else None,
            "change_word": board.get("change_word") if ours else None,
        }
        doc["without_circle"] = self.without
        return doc


def build(cwd: Path, until: datetime, prior: dict, log, *, agents=None, cache=None) -> dict:
    """`{circle: document body}` for the crew of `cwd`; `{}` where no circle is named."""
    try:
        found = crew_mod.find(crew_circle.checkout_of(cwd))
    except crew_mod.CrewError as exc:
        raise DocumentError(str(exc)) from None
    if found is None:
        raise DocumentError(f"no crew in {cwd}")
    try:  # without the home circle nothing can be placed: the documents stay as they are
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
        return docs
    run.read()
    return {c: run.assemble(c) for c in sorted(run.circles())}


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
    """What a revision counts: everything but when each source was last read."""
    sources = {n: {**s, "collected_at": None} for n, s in doc["sources"].items()}
    same = ("items", "members", "settings", "without_circle")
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
    target = folder / f"{circle}.json"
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
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise DocumentError("another collector runs on this machine") from None
        yield
    finally:
        os.close(fd)


def write(folder: Path, cwd: Path, until: datetime, log, **sources) -> list:
    """One run: every document read, built and replaced; the files written."""
    prior = read_prior(folder, log)
    docs = build(cwd, until, prior, log, **sources)
    if not docs:
        return []
    machine = document_id()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return [save(folder, c, body, prior.get(c), machine) for c, body in docs.items()]


def _folder(cwd: Path) -> Path:
    path, crew = open_ends.load_crew(crew_circle.checkout_of(cwd))
    return crew_circle.folder(crew_mod.state_dir(path, crew if path else None))


def _watch(cwd: Path) -> tuple:
    """(the board file, the folder of the state texts): a change there does not wait a minute."""
    path, crew = open_ends.load_crew(crew_circle.checkout_of(cwd))
    crew = crew if path else None
    return crew_mod.board_file(path, crew), crew_mod.state_dir(path, crew) / "member-state"


def _marks(board: Path, texts: Path) -> tuple:
    out = []
    for f in [board, *(sorted(texts.glob("*.json")) if texts.is_dir() else [])]:
        with contextlib.suppress(OSError):
            out.append((str(f), f.stat().st_mtime_ns))
    return tuple(out)


def _installed() -> list:
    return sorted(str(e.get("version")) for e in plugin_install.installs())


def loop(cwd: Path) -> int:
    log, begun = Log(), _installed()
    with lock(_folder(cwd)):
        while _installed() == begun:
            watch, at = _watch(cwd), time.monotonic()
            seen = _marks(*watch)
            try:
                write(_folder(cwd), cwd, datetime.now(timezone.utc), log)
            except (DocumentError, OSError) as exc:
                log(str(exc))
            log.turn()
            while time.monotonic() - at < EVERY_S and _installed() == begun:
                time.sleep(POLL_S)
                if time.monotonic() - at >= SETTLE_S and _marks(*watch) != seen:
                    break
    print("crew_document: the installed plugin changed, ending", file=sys.stderr)
    return 0


def once(cwd: Path) -> int:
    log, folder = Log(), _folder(cwd)
    held = lock(folder) if folder.is_dir() else contextlib.nullcontext()
    with held:
        files = write(folder, cwd, datetime.now(timezone.utc), log)
    for path in files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        print(f"{path}: revision {doc['revision']}, {len(doc['items'])} items")
    if not files:
        print("no repo of this crew names a circle; nothing written")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="crew_document.py", description=__doc__.split("\n")[0])
    p.add_argument("verb", choices=("once", "loop"))
    p.add_argument("--from", dest="start", default=".")
    args = p.parse_args(argv)
    cwd = Path(args.start).resolve()
    try:
        return once(cwd) if args.verb == "once" else loop(cwd)
    except DocumentError as exc:
        print(f"crew_document: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
