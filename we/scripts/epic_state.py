#!/usr/bin/env python3
"""A master's epic state from git: its plan, status, Updates Log and open PRs.

Read by ``hooks/compact_on_start.py`` (the epic block after a compaction) and
``hooks/epic_age_precompact.py`` (is the Updates Log stale?).

- ``resolve(board_line, roots)``: the epic number is the board line's ``epic`` field (a key or a
  number), else the trailing number of its ``name`` (the crew's ``naming.master``,
  ``<word>-<number>``); the plan is the one ``docs/plans/*-epic.md`` under ``roots`` whose
  frontmatter ``ticket:`` ends in ``-<number>`` or whose ``linked_epics`` lists such a key. No
  match or two → ``EpicError`` with ``NOT_FOUND``.
- ``updates_log(text)``: the entries ``- YYYY-MM-DD — …`` under ``## Updates Log``, oldest first
  (logs run both ways).
- ``story_keys(root, key)``: the keys of ``docs/plans/*-story.md`` whose frontmatter has
  ``epic: <key>``, newest plan first.
- ``open_prs(...)``: one ``gh search prs`` over the epic and story keys (query cut at
  ``QUERY_CAP``), ``GH_TIMEOUT`` seconds; any failure → None ("unknown"). ``runner`` is injected.
- ``is_stale(newest, tz)``: the newest entry is dated before yesterday in ``tz``; a plan without
  an Updates Log is stale (the first epic update adds it).
- ``finish_line(text, last_states, today)``: the epic's finish line (``references/epic-plan.md``
  § Finish line) against the board's last state per key: the line keys, those ``done``, the open
  ``## Extensions`` items, the age in days since ``created:``, and ``reached`` (every line key
  done); None without ``line:``. ``line_summary`` is its one line, the board pane's
  ``n/m line · k ext · age`` in words.
- ``wave_of(record, waves)`` / ``waves_view(keys, stories, waves)``: a story's wave (its first fix
  version named with the crew's ``waves.prefix``) and the open line keys grouped by wave, the
  nearest first, then ``no wave``; display only, empty without ``waves.source``.

CLI: ``epic_state.py line <epic plan> [--board FILE]`` prints the summary and the keys still open
on the line; the board file defaults to ``board.py path``. Exit 0, 2 on an unreadable plan or a plan
without ``line:``. ``epic_state.py waves <epic plan> [--board FILE]`` prints the open line keys by
wave from the ticket snapshot (exit codes as above; exit 0 and one line when the crew has no waves).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ready_gate

NOT_FOUND = "epic plan not found: set `epic` on your board line"
QUERY_CAP = 256
GH_TIMEOUT = 5
ENTRY = re.compile(r"^- \**(\d{4}-\d{2}-\d{2})\**\s*(.*)$")
DASHES = "\u2014\u2013 "
NUMBER = re.compile(r"(\d+)$")
EXTENSION_OPEN = re.compile(r"^- \[ \] ")

Runner = Callable[..., subprocess.CompletedProcess]


class EpicError(Exception):
    """No single epic plan for this master."""


def frontmatter(text: str) -> dict[str, Any]:
    """The flat ``key: value`` lines of a plan's frontmatter; ``[a, b]`` becomes a list."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out: dict[str, Any] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if not sep or line[:1].isspace():
            continue
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            out[key.strip()] = [
                v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()
            ]
        else:
            out[key.strip()] = value.strip("'\"")
    return out


def epic_number(board_line: dict[str, Any]) -> str | None:
    for field in ("epic", "name"):
        match = NUMBER.search(str(board_line.get(field) or "").strip())
        if match:
            return match.group(1)
    return None


def _matches(meta: dict[str, Any], number: str) -> bool:
    keys = [meta.get("ticket") or ""]
    linked = meta.get("linked_epics")
    keys += linked if isinstance(linked, list) else []
    return any(str(k).endswith(f"-{number}") for k in keys if k)


def resolve(board_line: dict[str, Any], roots: list[Path]) -> Path:
    number = epic_number(board_line)
    if number is None:
        raise EpicError(NOT_FOUND)
    found: set[Path] = set()
    for root in roots:
        for plan in sorted((root / "docs" / "plans").glob("*-epic.md")):
            try:
                meta = frontmatter(plan.read_text(encoding="utf-8"))
            except OSError:
                continue
            if _matches(meta, number):
                found.add(plan.resolve())
    if len({p.name for p in found}) != 1:
        raise EpicError(NOT_FOUND)
    return sorted(found)[0]


def updates_log(text: str) -> list[tuple[str, str]]:
    """(date, text) of each Updates Log entry, oldest first; a wrapped line joins its entry."""
    entries: list[list[str]] = []
    inside = False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.strip() == "## Updates Log"
            continue
        if not inside:
            continue
        match = ENTRY.match(line)
        if match:
            entries.append([match.group(1), match.group(2).lstrip(DASHES).strip()])
        elif entries and line.startswith("  ") and line.strip():
            entries[-1][1] += " " + line.strip()
    return sorted(((d, t) for d, t in entries), key=lambda e: e[0])


def story_keys(root: Path, key: str) -> list[str]:
    plans = []
    for plan in (root / "docs" / "plans").glob("*-story.md"):
        try:
            meta = frontmatter(plan.read_text(encoding="utf-8"))
        except OSError:
            continue
        if meta.get("epic") == key:
            story = meta.get("story") or meta.get("ticket") or plan.name[: -len("-story.md")]
            plans.append((plan.stat().st_mtime, str(story)))
    return [k for _, k in sorted(plans, reverse=True)]


def search_query(keys: list[str]) -> str:
    query = ""
    for key in keys:
        part = f'"{key}"' if not query else f' OR "{key}"'
        if len(query) + len(part) > QUERY_CAP:
            break
        query += part
    return query


def _run(cmd: list[str], cwd: Path, runner: Runner, timeout: int) -> subprocess.CompletedProcess:
    return runner(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, check=False)


def origin_owner(cwd: Path, runner: Runner = subprocess.run) -> str | None:
    try:
        url = _run(["git", "remote", "get-url", "origin"], cwd, runner, GH_TIMEOUT).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"[:/]([^/:]+)/[^/]+?(?:\.git)?$", url)
    return match.group(1) if match else None


def open_prs(
    cwd: Path, keys: list[str], runner: Runner = subprocess.run
) -> list[dict[str, Any]] | None:
    owner = origin_owner(cwd, runner)
    if not owner or not keys:
        return None
    cmd = ["gh", "search", "prs", "--state", "open", "--owner", owner]
    cmd += ["--json", "number,title,url,repository", search_query(keys)]
    try:
        result = _run(cmd, cwd, runner, GH_TIMEOUT)
        data = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return data if isinstance(data, list) else None


def today(tz: str, now: dt.datetime | None = None) -> dt.date:
    try:
        zone: dt.tzinfo = ZoneInfo(tz)
    except (KeyError, ValueError):  # an unknown zone or no tz database: UTC
        zone = dt.timezone.utc
    return (now or dt.datetime.now(dt.timezone.utc)).astimezone(zone).date()


def is_stale(newest: str | None, tz: str, now: dt.datetime | None = None) -> bool:
    if not newest:
        return True
    return dt.date.fromisoformat(newest) < today(tz, now) - dt.timedelta(days=1)


def open_extensions(text: str) -> int:
    """The unchecked ``- [ ]`` items under ``## Extensions``: work beyond the line, undecided."""
    count, inside = 0, False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.strip() == "## Extensions"
        elif inside and EXTENSION_OPEN.match(line):
            count += 1
    return count


def finish_line(
    text: str, last_states: dict[str, str], today_date: dt.date
) -> dict[str, Any] | None:
    meta = frontmatter(text)
    keys = ready_gate.line_keys(ready_gate.frontmatter(text))  # the one parser of `line:`
    if keys is None:
        return None
    done = [k for k in keys if last_states.get(k) == "done"]
    try:
        age: int | None = (today_date - dt.date.fromisoformat(str(meta.get("created")))).days
    except ValueError:
        age = None
    return {
        "keys": keys,
        "done": done,
        "open": [k for k in keys if k not in done],
        "extensions": open_extensions(text),
        "age": age,
        "reached": bool(keys) and len(done) == len(keys),
        "closed": closed_state(meta.get("status"), text),
    }


_ANSWERED = re.compile(r"good as is\?? answered \(Q\d+\): good\b", re.IGNORECASE)


def closed_state(status: object, text: str) -> str | None:
    """Why the finish line asks nothing more: the plan is done or parked, or its Updates Log
    records the closing question answered with good."""
    word = str(status or "").split()[:1]
    if word and word[0] in ("done", "parked"):
        return f"status {word[0]}"
    if any(_ANSWERED.search(str(entry)) for entry in updates_log(text)):
        return "good as is? answered"
    return None


def line_summary(line: dict[str, Any]) -> str:
    parts = [
        f"{len(line['done'])}/{len(line['keys'])} line done",
        f"{line['extensions']} extensions open",
    ]
    if line["age"] is not None:
        parts.append(f"{line['age']} d old")
    if line["closed"]:
        parts.append(f"finish line closed ({line['closed']})")
    elif line["reached"]:
        parts.append("finish line reached")
    return " · ".join(parts)


def wave_of(record: dict[str, Any] | None, waves: dict[str, Any]) -> str | None:
    """The story's wave: its first version whose name starts with `waves.prefix`; None without
    `waves.source`, without a record or without such a version."""
    if not waves.get("source") or not isinstance(record, dict):
        return None
    prefix = str(waves.get("prefix") or "")
    names = [
        v for v in record.get("versions") or [] if isinstance(v, str) and v.startswith(prefix)
    ]
    return min(names, key=_wave_order) if names else None


def _wave_order(name: str) -> tuple:
    """Wave 2 before Wave 10: digits compare as numbers."""
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", name))


def waves_view(
    keys: list[str], stories: dict[str, dict[str, Any]], waves: dict[str, Any]
) -> list[str]:
    """One line per wave, the next wave first, then `no wave`: `Wave 1: A-1, A-2`. Display only; no
    gate reads it. Empty without `waves.source`."""
    if not waves.get("source"):
        return []
    groups: dict[str | None, list[str]] = {}
    for key in keys:
        groups.setdefault(wave_of(stories.get(key), waves), []).append(key)
    named = sorted((w for w in groups if w), key=_wave_order)
    lines = [f"{w}: {', '.join(groups[w])}" for w in named]
    if None in groups:
        lines.append(f"no wave: {', '.join(groups[None])}")
    return lines


def _board_file() -> str:
    board = Path(__file__).resolve().parent / "board.py"
    done = subprocess.run(
        [sys.executable, str(board), "path"], capture_output=True, text=True, check=False
    )
    return done.stdout.strip()


def _waves_cli(args: argparse.Namespace) -> int:
    try:
        text = Path(args.plan).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"{args.plan}: unreadable ({type(exc).__name__})", file=sys.stderr)
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent / "command_center"))
    import ticket_snapshot as snap  # noqa: PLC0415 (the CLI alone reads the snapshot)

    board, crew = snap.locate(args.board)
    waves = (crew or {}).get("waves") or {}
    if not waves.get("source"):
        print("waves: none configured (crew `waves.source`)")
        return 0
    keys = ready_gate.line_keys(ready_gate.frontmatter(text))
    if keys is None:
        print(f"{args.plan}: no `line:`; draw the finish line first", file=sys.stderr)
        return 2
    import board as board_mod  # noqa: PLC0415

    rows = board_mod.StateDir(args.board or _board_file()).last_rows()
    todo = [k for k in keys if (rows.get(k) or {}).get("to") != "done"]
    stale = float((crew.get("flow") or {}).get("tickets_stale_min") or 45)
    stories, _epics, header, _fresh = snap.read_records(
        snap.path_for(board) if board else None, dt.datetime.now(dt.timezone.utc), stale
    )
    print(header)
    if waves.get("file"):
        print(f"waves: guideline, goals and log in {waves['file']}")
    for line in waves_view(todo, stories, waves) or ["nothing open on the line"]:
        print(line)
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="epic_state.py")
    sub = parser.add_subparsers(dest="verb", required=True)
    cmd = sub.add_parser("line", help="the epic's finish line against the board")
    cmd.add_argument("plan")
    cmd.add_argument("--board")
    wv = sub.add_parser("waves", help="the epic's open line stories by wave (display, no gate)")
    wv.add_argument("plan")
    wv.add_argument("--board")
    args = parser.parse_args(argv)
    if args.verb == "waves":
        return _waves_cli(args)
    try:
        text = Path(args.plan).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"{args.plan}: unreadable ({type(exc).__name__})", file=sys.stderr)
        return 2
    import board as board_mod  # noqa: PLC0415 (the CLI alone needs the board)

    rows = board_mod.StateDir(args.board or _board_file()).last_rows()
    states = {k: str(r.get("to") or "") for k, r in rows.items()}
    line = finish_line(text, states, today("UTC"))
    if line is None:
        print(f"{args.plan}: no `line:`; draw the finish line first", file=sys.stderr)
        return 2
    print(line_summary(line))
    if line["open"]:
        print("open on the line: " + ", ".join(line["open"]))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main(sys.argv[1:]))
