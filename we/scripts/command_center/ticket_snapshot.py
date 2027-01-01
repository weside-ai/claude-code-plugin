#!/usr/bin/env python3
"""The ticket snapshot beside the board: its one writer and its one reader.

Usage:
  ticket_snapshot.py write [--board FILE]     ticket MCP JSON on stdin; prints the file it wrote

The ticket system is read by a session through its ticket MCP (the coordinator on its tick); this
script calls no ticket system. `write` takes that answer on stdin and writes
`<board stem>-tickets.json` beside the board (`--board`, else the crew's board) in one atomic step:
a temp file in the same folder, then `os.replace`, so a reader sees the old file or the new one,
never half of one. The file is `{"schema_version": 2, "@taken": <UTC now>, "stories": {<KEY>:
<record>…}, "epics": {<KEY>: <record>…}}`; a record carries `status` and, where the answer has
them, `summary`, `epic` (the parent's key), `components`, `owners` (the `owner-*` labels),
`versions` (the fix version names), `priority`, `due` (the due date, `YYYY-MM-DD`), `updated` (UTC) and `labels` as they came
(missing where the answer has none: not known; `crew_document.py` decides what a label means). A crew with `flow.board_jql` has a third section `board`, `{KEY: record}` with `is_epic`
beside the others: parked and lately finished stories. Only `command_center/crew_document.py` and
`board.py` (`check`, and the epic of a started story) read it (`read_board`), so no other reader shows a story it did not show before. There is no other write path: `ticket_fetch.py` (the scheduled
fetch from the ticket system's REST search) calls `write` as a function, `crew_wishes.py` calls `write_one`.

One ticket alone (`write_one`): a ticket just read back replaces its record, in the section its
state belongs to, and the record keeps when that was (`read_at`). `@taken` stays: it is how old all the others are.
A whole snapshot whose fetch began before that moment (`begun`), or whose answer holds an older
`updated` of the ticket, was read before the change and keeps the record. Both take one lock,
`<board stem>-tickets.lock`, so neither loses the other's write.

Input shapes (`records`): an object `{KEY: status name}`; a list of issues `[{key, fields: {status:
{name}, summary, parent: {key}, components: [{name}], labels, priority: {name}, duedate, updated, fixVersions: [{name}],
issuetype: {name}}}]` or `[{key, status}]`; or `{"issues": [...]}` as a search answer carries it.
An issue whose `issuetype` is `Epic` goes to `epics`, every other one to `stories`. Anything else is
refused with exit 2 and nothing is written.

`read_records` (`(stories, epics, header line, fresh)`) and `read` (the stories' key → status, the
Zentrale's and the standup's reader: `(mapping, header line, fresh)`). Without a file the line is
`tickets: not read (no snapshot)`, a file of another `schema_version` is `tickets: not read
(schema_version N)`; a snapshot whose `@taken` is older than `flow.tickets_stale_min` (`crew.py`,
default 45), or that has none, is `tickets: stale since <@taken>` and is not fresh: its stories
are not shown as current.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import crew as crew_mod  # noqa: E402
import flow_intervals as fi  # noqa: E402

SCHEMA_VERSION = 2
ISO = "%Y-%m-%dT%H:%M:%SZ"
RESERVED = ("schema_version", "@taken")
EPIC = "epic"  # issuetype name, case-insensitive
SECTIONS = ("stories", "epics", "board")
ASIDE = timedelta(minutes=10)  # how old an answer may be that a session hands over


def path_for(board: Path) -> Path:
    return board.with_name(f"{board.stem}-tickets.json")


def _name(value):
    return value.get("name") if isinstance(value, dict) else value


def due_date(value) -> str | None:
    """A `YYYY-MM-DD` day that exists, else None."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        date.fromisoformat(value)
    except ValueError:
        return None
    return value


def _record(item: dict) -> dict:
    """One issue's record: `status` always, the other fields where the answer carries them."""
    fields = item.get("fields") or {}
    status = fields.get("status")
    name = _name(status if status is not None else item.get("status"))
    if not isinstance(name, str):
        raise ValueError(f"{item['key']}: no status name")
    rec = {"status": name}
    if isinstance(fields.get("summary"), str):
        rec["summary"] = fields["summary"]
    parent = fields.get("parent")
    if isinstance(parent, dict) and isinstance(parent.get("key"), str):
        rec["epic"] = parent["key"]
    if isinstance(fields.get("components"), list):
        rec["components"] = [n for n in map(_name, fields["components"]) if isinstance(n, str)]
    if isinstance(fields.get("labels"), list):
        rec["owners"] = [
            x for x in fields["labels"] if isinstance(x, str) and x.startswith("owner-")
        ]
        rec["labels"] = fields["labels"]
    if isinstance(fields.get("fixVersions"), list):
        rec["versions"] = [n for n in map(_name, fields["fixVersions"]) if isinstance(n, str)]
    if isinstance(_name(fields.get("priority")), str):
        rec["priority"] = _name(fields["priority"])
    if due_date(fields.get("duedate")):
        rec["due"] = fields["duedate"]
    updated = fields.get("updated")  # Jira writes `+0100`; Python 3.9 reads only `+01:00`
    updated = (
        fi.parse_ts(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", updated))
        if isinstance(updated, str)
        else None
    )
    if updated is not None:
        rec["updated"] = updated.astimezone(timezone.utc).strftime(ISO)
    return rec


def records(data) -> tuple:
    """`(stories, epics)`, each `{KEY: record}`, from the ticket MCP's answer (module docstring §
    Input shapes)."""
    if isinstance(data, dict) and isinstance(data.get("issues"), list):
        data = data["issues"]
    if isinstance(data, dict):
        out = {k: v for k, v in data.items() if k not in RESERVED}
        if all(isinstance(k, str) and isinstance(v, str) for k, v in out.items()):
            return {k: {"status": v} for k, v in out.items()}, {}
        raise ValueError("an object of key → status name is needed")
    if isinstance(data, list):
        stories, epics = {}, {}
        for item in data:
            if not isinstance(item, dict) or not isinstance(item.get("key"), str):
                raise ValueError("an issue without a key")
            kind = _name((item.get("fields") or {}).get("issuetype"))
            is_epic = isinstance(kind, str) and kind.casefold() == EPIC
            (epics if is_epic else stories)[item["key"]] = _record(item)
        return stories, epics
    raise ValueError("no object and no list of issues")


@contextlib.contextmanager
def _locked(board: Path):
    """The one lock of both writers, held for a read and a write of the file."""
    lock = path_for(board).with_suffix(".lock")
    fd = os.open(str(lock), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _put(target: Path, doc: dict) -> Path:
    """The one write: a temp file beside the target, then `os.replace`."""
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target


def write(
    board: Path,
    stories: dict,
    now: datetime,
    epics: dict | None = None,
    parked: dict | None = None,
    begun: datetime | None = None,
) -> Path:
    """The whole snapshot. `parked` is the section `board`, left out when None (not fetched);
    `begun`: when the first ticket of it was read, `ASIDE` ago where the caller cannot say."""
    target = path_for(board)
    doc = {
        "schema_version": SCHEMA_VERSION,
        "@taken": now.strftime(ISO),
        "stories": dict(stories),
        "epics": dict(epics or {}),
    }
    if parked is not None:
        doc["board"] = dict(parked)
    with _locked(board):
        _keep_read_back(doc, _load(target)[0] or {}, begun or now - ASIDE)
        return _put(target, doc)


def _keep_read_back(doc: dict, old: dict, begun: datetime) -> None:
    """Put the records of `old` that were read alone, and later than `doc`, back into it."""
    for section in SECTIONS:
        for key, rec in _records_of(old.get(section)).items():
            read_at = fi.parse_ts(rec.get("read_at"))
            if read_at is None:
                continue
            fetched = [doc[s][key] for s in SECTIONS if key in doc.get(s, {})]
            newest = max((r.get("updated") or "" for r in fetched), default="")
            if begun <= read_at or (newest and newest < (rec.get("updated") or "")):
                _place(doc, section, key, rec)


def _place(doc: dict, section: str, key: str, rec: dict) -> None:
    """`rec` in `section` alone; in `stories` where the file has no such section, since one that
    holds a single ticket would say that the others are gone."""
    for name in SECTIONS:
        doc.get(name, {}).pop(key, None)
    doc[section if section in doc else "stories"][key] = rec


def write_one(board: Path, issue: dict, read_at: datetime, parked: bool) -> None:
    """The record of one ticket as it was read at `read_at` (an issue as `records` takes it);
    `parked`: its state is one of the section `board`. Without a snapshot there is nothing to do."""
    stories, epics = records([issue])
    [(key, rec)] = {**stories, **epics}.items()
    at = read_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")
    rec = {**rec, "read_at": f"{at[:-3]}Z"}
    if parked and epics:
        rec["is_epic"] = True
    target = path_for(board)
    with _locked(board):
        doc = _load(target)[0]
        if doc is None:
            return
        for name in SECTIONS[:2]:
            doc.setdefault(name, {})
        _place(doc, "board" if parked else "epics" if epics else "stories", key, rec)
        _put(target, doc)


def _records_of(value) -> dict:
    if not isinstance(value, dict):
        return {}
    return {
        k: v for k, v in value.items() if isinstance(v, dict) and isinstance(v.get("status"), str)
    }


def _load(path: Path | None) -> tuple:
    """(the snapshot's object or None, why not read)."""
    if path is None or not path.is_file():
        return None, "no snapshot"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, type(exc).__name__
    if not isinstance(data, dict):
        return None, "no object"
    if data.get("schema_version") != SCHEMA_VERSION:
        return None, f"schema_version {data.get('schema_version')}"
    return data, ""


def read_records(path: Path | None, until: datetime, stale_min: float) -> tuple:
    """(stories, epics, header line, fresh); `stale_min` is the crew's flow.tickets_stale_min."""
    data, why = _load(path)
    if data is None:
        return {}, {}, f"tickets: not read ({why})", False
    stories, epics = _records_of(data.get("stories")), _records_of(data.get("epics"))
    taken = fi.parse_ts(data.get("@taken"))
    if taken is None:
        return stories, epics, "tickets: stale since unknown (no @taken)", False
    if until - taken > timedelta(minutes=stale_min):
        return stories, epics, f"tickets: stale since {taken.strftime(ISO)}", False
    minutes = int((until - taken).total_seconds() // 60)
    return stories, epics, f"tickets: taken {taken.strftime(ISO)} ({minutes} min old)", True


def taken(path: Path | None) -> datetime | None:
    """When the snapshot was taken, None when it is not read or does not say."""
    data, _why = _load(path)
    return fi.parse_ts((data or {}).get("@taken"))


def read_board(path: Path | None) -> dict | None:
    """The section `board` (parked and lately finished stories), None when the file has none. Its
    age is the snapshot's (`read_records`)."""
    data, _why = _load(path)
    section = (data or {}).get("board")
    return _records_of(section) if isinstance(section, dict) else None


def read(path: Path | None, until: datetime, stale_min: float) -> tuple:
    """(the stories' key → status name, header line, fresh)."""
    stories, _epics, line, fresh = read_records(path, until, stale_min)
    return {k: v["status"] for k, v in stories.items()}, line, fresh


def locate(board_arg: str | None) -> tuple:
    """`(board file or None, crew or None)` from `--board`, else the crew found from the cwd."""
    try:
        crew_path, crew = crew_mod.find_and_load(Path.cwd())
    except crew_mod.CrewError:
        crew_path, crew = None, None
    board, _ = fi.locate_board(SimpleNamespace(board=board_arg), Path.cwd(), crew_path, crew)
    return board, crew


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ticket_snapshot.py", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write", help="ticket MCP JSON on stdin → <board stem>-tickets.json")
    w.add_argument("--board")
    args = p.parse_args(argv)
    try:
        stories, epics = records(json.load(sys.stdin))
    except ValueError as exc:
        print(f"ticket_snapshot: refused, nothing written ({exc})", file=sys.stderr)
        return 2
    board, _ = locate(args.board)
    if board is None:
        print("ticket_snapshot: no board (no crew, no --board), nothing written", file=sys.stderr)
        return 2
    print(write(board, stories, datetime.now(timezone.utc), epics))
    return 0


if __name__ == "__main__":
    sys.exit(main())
