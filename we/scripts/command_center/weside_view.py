#!/usr/bin/env python3
"""The Zentrale's sections and lanes as weside's board has them, from the file the carrier keeps
(`<state dir>/crew/<circle id>.weside.json`; its shape: `we/docs/board.md` § The crew in weside).

It never calls weside and writes nothing. `apply` turns the local sections into the shown ones and
returns the `weside` part of `zentrale.py`'s document: `from` (`weside` or `machine`), `line` (one
sentence for the head), `detail` (what the reader can do, a line of its own, or null), `ok` (false when something is wrong), and,
when weside is shown, `lanes` (the strips), `gaps` (the times nothing is known of), `running` (sessions
that have a lane even without a strip) and `gaps_unknown` (why an ongoing gap cannot be told, or null).

The strips follow a rule every reader of weside's log shares; its cases are
`fixtures/crew_lanes_case.json`.

- weside is shown while the collector runs, the last contact worked and is younger than three minutes.
- A row or session that only the machine knows is added, a session whose own board line is newer here
  replaces weside's; both carry `local: true`, so a local value never reads as weside's.
- What weside is not sent (a withheld title, a row's classes and master, a session's plugin and
  model) is filled in from the machine's own row of the same key.
- Accounts, quota, CI runs and locks are the machine's in either case: weside has none.
- None, and nothing changed: no circle, or a machine where neither a collector nor a carrier ever ran.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import crew_circle  # noqa: E402
import crew_terminal_answers  # noqa: E402
import crew_view  # noqa: E402
import flow_intervals as fi  # noqa: E402
import open_ends  # noqa: E402

SCHEMA_VERSION = 1
FRESH = timedelta(minutes=3)
LANES_HOURS = 24
# weside's limits: the machine is silent after three minutes, a source after three of its intervals.
CARRIER_SILENT_AFTER = timedelta(seconds=180)
SOURCE_INTERVALS = 3
SESSIONS = "sessions"
WAITS_ON = "waiting:role"
# Another activity, or none, draws nothing: it is no idle time.
ACTIVITIES = frozenset(fi.LANE_KINDS) - {"no-data", "waiting:<role>"} | {WAITS_ON}
SECTIONS = ("owner", "red", "waiting")
# How the head's line begins: always what is really shown, and `weside not reachable` only where it is.
NOT_REACHABLE = "weside not reachable"
NOT_IN_SYNC = "not in sync with weside"
SENDS_NOTHING = "this machine sends nothing new to weside"
UNREADABLE = "can't read the data from weside"
SYNC_DOWN = "sync isn't running · `weside crew service status` says why"
COLLECTOR_DOWN = "collector isn't running"
CLI_OLD = "weside CLI is too old · update it"
PLUGIN_OLD = "plugin is too old · update it"
# The carrier's reason codes (board.md § The crew in weside owns the list) in words: at the end of the
# line, or on a line of their own where the reader can do something. An unknown code gets no words.
AT_THE_END = {
    "network": "no network",
    "no_answer": "no answer",
    "server": "server error",
    "no_document": "nothing to send for this circle yet",
    "refused": "weside rejected the data, see log",
}
OWN_LINE = {
    "login": "sign-in rejected · run `weside auth login`",
    "second_factor": "your account uses a second factor · the weside CLI doesn't support it yet",
    "other_account": "another weside account is signed in · see `weside crew service status`",
    "no_circle": "circle not found · check `weside.circle_id` in .weside/config.json",
    "other_machine": "board moved to another machine{moved} · `weside crew move` brings it back",
    "version": CLI_OLD,
}


class NotShown(Exception):  # noqa: N818 (a state of the view, not an error of the program)
    """Why the machine's own state is shown: how the line begins, what it ends with, the line below."""

    def __init__(self, lead: str, *end: str | None, detail: str | None = None):
        super().__init__(lead, *end)
        self.lead, self.end, self.detail = lead, [e for e in end if e], detail


class NoBoardError(Exception):
    """Nothing is wrong, weside has nothing of this circle yet; the message begins the line."""


def ago(delta: timedelta) -> str:
    seconds = max(0, int(delta.total_seconds()))
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min" if seconds < 3600 else crew_view.age_text(seconds)


def _reason(reason, until: datetime) -> tuple:
    """(code, words at the line's end, words of a line of their own); three None without a known code."""
    reason = reason if isinstance(reason, dict) else {}
    code = reason.get("code")
    if not isinstance(code, str) or code not in {**AT_THE_END, **OWN_LINE}:
        return None, None, None
    detail = OWN_LINE.get(code)
    if code == "other_machine":
        at = fi.parse_ts(reason.get("moved_at"))
        today = at and at.date() == until.date()
        moved = "" if not at else f", {at:%H:%M} UTC" if today else f", {at:%d %b}"
        detail = detail.format(moved=moved)
    elif code == "version":
        found, known = reason.get("found"), reason.get("known")
        if isinstance(found, int) and isinstance(known, int) and found < known:
            detail = PLUGIN_OLD
    return code, AT_THE_END.get(code), detail


def _file(crew_path, crew, cwd: Path) -> tuple:
    """(the carrier's file, whether a collector runs); (None, False) without a circle."""
    place = crew_terminal_answers.place_of(crew_path, crew, cwd)
    if place is None:
        return None, False
    return place.board, crew_circle.collector_runs(place.folder.parent)


def sign_in_line(crew_path, crew, cwd: Path) -> str | None:
    """The sentence of a session's start while the carrier's file says the sign-in was rejected or is
    gone; only its reason code is read, no text of the file is ever shown."""
    place = crew_terminal_answers.place_of(crew_path, crew, cwd)
    if place is None or not place.board.is_file():
        return None
    reason = json.loads(place.board.read_text(encoding="utf-8")).get("reason")
    if not isinstance(reason, dict) or reason.get("code") != "login":
        return None
    return f"Crew board {NOT_IN_SYNC}: {OWN_LINE['login']}"


def load(path: Path) -> dict:
    """The file without a control character in any text; raises `NotShown`."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise NotShown(NOT_IN_SYNC, "no contact yet", detail=SYNC_DOWN) from None
    except (OSError, ValueError):
        raise NotShown(NOT_IN_SYNC, UNREADABLE) from None
    data = open_ends.clean(data)
    if not isinstance(data, dict):
        raise NotShown(NOT_IN_SYNC, UNREADABLE)
    version = data.get("schema_version")
    if version != SCHEMA_VERSION:
        newer = isinstance(version, int) and version > SCHEMA_VERSION
        raise NotShown(NOT_IN_SYNC, detail=PLUGIN_OLD if newer else CLI_OLD)
    return data


def _contact(data: dict, until: datetime, collector: bool) -> datetime:
    """When weside was last heard; raises unless it is in contact."""
    at = fi.parse_ts(data.get("read_at"))
    heard = f"last contact {ago(until - at)} ago" if at else "no contact yet"
    code, end, detail = _reason(data.get("reason"), until)
    if code == "no_document" and not collector:
        raise NotShown(SENDS_NOTHING, detail=COLLECTOR_DOWN)  # why there is none
    if code == "no_document" and at is None:
        raise NoBoardError("first sync with weside pending")
    # a refused batch or document leaves weside reachable: it answers, with an old state of this machine
    if data.get("reachable") is not True or code:
        lead = NOT_REACHABLE if code in ("network", "no_answer", "server") else NOT_IN_SYNC
        raise NotShown(lead, heard, end, detail=detail)
    if at is None or until - at >= FRESH:
        raise NotShown(NOT_IN_SYNC, heard, detail=SYNC_DOWN)
    if not collector:
        raise NotShown(SENDS_NOTHING, detail=COLLECTOR_DOWN)
    return at


def _items(state: dict, kind: str) -> list:
    return [
        i
        for i in state.get("items") or []
        if i.get("kind") == kind and isinstance(i.get("facts"), dict)
    ]


def _age(since, until: datetime) -> int | None:
    at = fi.parse_ts(since)
    return max(0, int((until - at).total_seconds())) if at else None


def _row(item: dict, mine: dict | None, until: datetime) -> dict:
    """weside's open end as an `open_ends` row; what it does not carry comes from `mine`."""
    facts, own = item["facts"], mine or {}
    holder = facts.get("holder") or own.get("holder") or open_ends.NO_HOLDER
    if str(own.get("holder") or "").startswith(f"{holder} ("):
        holder = own["holder"]  # `ABC-1-fix (no session)`: weside is sent the bare name
    return {
        "kind": KINDS.get(facts.get("end_kind"), str(facts.get("end_kind"))),
        "item": str(facts.get("item") or item.get("key")),
        "title": (item.get("text") or {}).get("title") or own.get("title") or "",
        "holder": holder,
        "for": facts.get("for") or own.get("for") or "",
        "master": own.get("master") or "",
        "since": facts.get("since") or "unknown",
        "since_note": own.get("since_note") or "",
        "age_s": _age(facts.get("since"), until),
        "source": item.get("source") or "",
        "classes": own.get("classes") or [],
        "red": facts.get("red") is True,
    }


KINDS = {end: kind for kind, end in open_ends.END_KINDS.items()}


def rows(state: dict, sections: dict, until: datetime) -> dict:
    """The three row sections."""
    ends = _items(state, "open_end")
    out = {}
    for name in SECTIONS:
        mine = {(r["kind"], r["item"]): r for r in sections[name]}
        shown = []
        for item in ends:
            if item["facts"].get("section") == name:
                key = (KINDS.get(item["facts"].get("end_kind")), item["facts"].get("item"))
                shown.append(_row(item, mine.pop(key, None), until))
        shown += [r if r["kind"] == "account" else {**r, "local": True} for r in mine.values()]
        shown.sort(key=lambda r: (r["since"] != "unknown", r["since"]))
        out[name] = shown
    return out


def sessions(state: dict, working: list, until: datetime) -> list:
    """Section Working, in the crew view's order."""
    theirs = _items(state, "session")
    names = {i["key"]: i["facts"].get("name") for i in theirs}
    mine = {e["session_id"]: e for e in working}
    out = []
    for item in theirs:
        facts, own = item["facts"], mine.pop(item["key"], None)
        said, here = fi.parse_ts(facts.get("said_at")), fi.parse_ts((own or {}).get("said_at"))
        if here and (said is None or here > said):
            out.append({**own, "local": True})
            continue
        on = facts.get("waiting_on")
        blocked = facts.get("blocked_kind")
        out.append(
            {
                **dict.fromkeys(crew_view.FIELDS),
                "plugin": "?",
                **(own or {}),
                "name": facts.get("name") or item["key"],
                "session_id": item["key"],
                "role": facts.get("role") or "?",
                "state": facts.get("state"),
                "doing": (item.get("text") or {}).get("doing"),
                "keys": facts.get("keys") or [],
                "waiting_on": names.get(on, on),
                "blocked_kind": blocked,
                "since": facts.get("since"),
                "age_s": _age(facts.get("since"), until),
                "starter": names.get(facts.get("started_by")) or (own or {}).get("starter"),
                "said_at": facts.get("said_at"),
                "waits": bool(on or blocked or facts.get("state") == "blocked"),
            }
        )
    return crew_view.ordered(out + [{**e, "local": True} for e in mine.values()])


def board_silences(state: dict, start: datetime, now: datetime) -> list:
    """The silences still going on, judged from a state read at `now`: the whole machine since it was
    last heard, and the sessions alone when their source fell behind while the machine still spoke."""
    heard = fi.parse_ts((state.get("board") or {}).get("heard_at"))
    carrier = heard is None or now - heard > CARRIER_SILENT_AFTER
    spans = [(heard or start, now)] if carrier else []
    source = (state.get("sources") or {}).get(SESSIONS)
    if source is None:
        return spans
    if source.get("collected_at") is None:
        return [*spans, (start, now)]
    age = source.get("age")
    if age is not None:
        since = now - timedelta(seconds=age)
        spoke_until = heard if carrier and heard else now
        if spoke_until - since > SOURCE_INTERVALS * timedelta(seconds=source["every_s"]):
            spans.append((since, now))
    return spans


def live_silences(read_at, document: Path, now: datetime) -> tuple:
    """(silences still going on, why they cannot be told or None) on the crew's own machine. The
    carrier's file keeps the board's `heard_at` and ages from its last new log row, so they say
    nothing about now: the machine's own two times do, each past its own limit."""
    try:
        source = json.loads(document.read_text(encoding="utf-8"))["sources"][SESSIONS]
        collected = fi.parse_ts(source["collected_at"])
        limit = SOURCE_INTERVALS * timedelta(seconds=source["every_s"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        collected, limit = None, None
    spans, unknown = [], []
    for what, at, most in (
        ("contact with weside", fi.parse_ts(read_at), CARRIER_SILENT_AFTER),
        ("reading of the sessions", collected, limit),
    ):
        if at is None:
            unknown.append(what)
        elif now - at > most:
            spans.append((at, now))
    why = f"gap not known: no time of the last {' or '.join(unknown)}" if unknown else None
    return spans, why


def strips(
    state: dict,
    changes: list,
    now: datetime,
    *,
    ongoing: list | None = None,
    log_begins: bool = False,
    hours: int = LANES_HOURS,
) -> tuple:
    """(gaps, `{session key: {runs, stretches}}`) of the `hours` before `now`; a stretch is
    `[activity, waiting_on, from, until]`. `ongoing`: the silences still going on, None to judge them
    from `state`. `log_begins`: the first of `changes` is the log's first row."""
    start = now - timedelta(hours=hours)
    stands = {i["key"]: i["facts"] for i in _items(state, "session")}
    log: dict = {key: [] for key in stands}
    silences = list(board_silences(state, start, now) if ongoing is None else ongoing)
    for c in changes:
        if c.get("kind") == "session":
            log.setdefault(c.get("key"), []).append(c)
        elif (c.get("kind"), c.get("key")) in (("carrier", "carrier"), ("source", SESSIONS)):
            after = c.get("after") or {}
            span = fi.parse_ts(after.get("silent_from")), fi.parse_ts(after.get("silent_until"))
            if all(span):
                silences.append(span)
    drawn = {key: _strip(log[key], stands.get(key), start, now) for key in sorted(log)}
    gaps = _joined(silences, start, now)
    began = [fi.parse_ts(c.get("logged_at")) for c in changes] if log_begins else []
    began = min((b for b in began if b), default=None)
    if began and began > start:
        # the first batch may tell of a time before itself
        firsts = [strip[0][2] for strip in drawn.values() if strip]
        gaps = _joined([(start, min([began, *firsts])), *gaps], start, now)
    lanes = {}
    for key, strip in drawn.items():
        runs = not log[key] or log[key][-1].get("op") != "removed"
        stretches = [[k, on, a, b] for k, on, x, y in strip for a, b in _without(x, y, gaps)]
        if runs or stretches:
            lanes[key] = {"runs": runs, "stretches": stretches}
    return gaps, lanes


def _strip(rows: list, stands: dict | None, start: datetime, now: datetime) -> list:
    """What one session did, as if nothing had ever been silent."""
    facts = (rows[0].get("before") if rows else stands) or {}
    out: list = []
    begin = start
    for row in [*rows, None]:
        moment = now if row is None else fi.parse_ts(row.get("written_at") or row.get("logged_at"))
        moment = min(max(moment or begin, begin), now)
        kind = facts.get("activity")
        if kind in ACTIVITIES and moment > begin:
            on = facts.get("waiting_on") if kind == WAITS_ON else None
            if out and out[-1][3] == begin and out[-1][:2] == [kind, on]:
                out[-1][3] = moment
            else:
                out.append([kind, on, begin, moment])
        if row is not None:
            facts, begin = row.get("after") or {}, moment
    return out


def _joined(spans: list, start: datetime, now: datetime) -> list:
    """Inside the window, in order, and one where they touch."""
    out: list = []
    for a, b in sorted((max(a, start), min(b, now)) for a, b in spans):
        if a >= b:
            continue
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def _without(begin: datetime, end: datetime, gaps: list) -> list:
    parts = [(begin, end)]
    for a, b in gaps:
        parts = [p for x, y in parts for p in ((x, min(y, a)), (max(x, b), y)) if p[0] < p[1]]
    return parts


def lanes(state: dict, changes: list, now: datetime, ongoing: list) -> dict:
    """The strips as the pane draws them: `flow_intervals` intervals with names, the gaps beside
    them, and the running sessions."""
    gaps, drawn = strips(state, changes, now, ongoing=ongoing)
    names = {i["key"]: i["facts"].get("name") for i in _items(state, "session")}
    intervals, running = [], []
    for key, lane in drawn.items():
        own = [c.get("after") or c.get("before") or {} for c in changes if c.get("key") == key]
        who = names.get(key) or (own[-1].get("name") if own else None) or key
        if lane["runs"]:
            running.append(who)
        for activity, on, a, b in lane["stretches"]:
            kind = f"waiting:{names.get(on) or on or 'role'}" if activity == WAITS_ON else activity
            intervals.append(
                {"who": who, "kind": kind, "start": open_ends.iso(a), "end": open_ends.iso(b)}
            )
    return {
        "lanes": intervals,
        "gaps": [{"start": open_ends.iso(a), "end": open_ends.iso(b)} for a, b in gaps],
        "running": running,
    }


def apply(crew_path, crew, cwd: Path, sections: dict, until: datetime) -> dict | None:
    """The `weside` part of the document (module docstring); replaces the rows and sessions in
    `sections` when weside is shown."""
    path, collector = _file(crew_path, crew, cwd)
    if path is None or not (collector or path.is_file()):
        return None
    here = f"showing this machine only, {until:%H:%M} UTC"
    try:
        data = load(path)
        at = _contact(data, until, collector)
        document = path.with_name(path.name.replace(".weside.json", ".json"))
        state = data.get("state")
        if not isinstance(state, dict) or state.get("board") is None:
            raise NoBoardError("weside has no board for this circle yet")
        try:
            shown = {**rows(state, sections, until)}
            shown["working"] = sessions(state, sections["working"], until)
            silent, unknown = live_silences(data.get("read_at"), document, until)
            drawn = lanes(state, data.get("changes") or [], until, silent)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise NotShown(NOT_IN_SYNC, UNREADABLE) from None
    except NoBoardError as exc:
        line = f"{exc} · {here}"
        return {"from": "machine", "ok": True, "line": line, "detail": None}
    except NotShown as exc:
        line = " · ".join([exc.lead, here, *exc.end])
        return {"from": "machine", "ok": False, "line": line, "detail": exc.detail}
    sections.update(shown)
    line = f"from weside · {ago(until - at)} ago"
    return {
        "from": "weside",
        "ok": True,
        "line": line,
        "detail": None,
        **drawn,
        "gaps_unknown": unknown,
    }
