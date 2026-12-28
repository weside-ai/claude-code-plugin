#!/usr/bin/env python3
"""The crew's brief: the one file a crew writes about how it works, as lines of the crew document.

Usage:
  crew_brief.py [--from DIR]     what is wrong or old in the brief of that crew, one line each
                                 (1: it cannot be read)

`crew_document.py` calls `read` for the document; a sweep of the crew runs the command.

The file is the crew file's `files.brief` and no other; it lies inside the repo that holds the crew
file, also after every link. A line is `- <member>: <sentence> (<source>, <YYYY-MM-DD>)`, without
`<member>:` for all, under a heading of `TOPICS`. Everything that leaves is such a line; anything
else is named and left here. The topic `roles` comes from the crew file itself and is not written by
hand; its date is that file's last commit.

A line is old after `OLD_DAYS`, or when its source is a file of the repo whose last commit is
younger than the line's date (by git: a checkout rewrites the times on disk). An old line still
leaves, with its date.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import crew as crew_mod  # noqa: E402

TOPICS = ("decides", "question_path", "order")  # written by hand; `roles` is made here
MAX_BYTES = 32 * 1024
OLD_DAYS = 7
LINE = re.compile(r"- +(?P<sentence>.+?) +\((?P<source>[^()]+), *(?P<date>\d{4}-\d{2}-\d{2})\)")
MEMBER = re.compile(r"(?P<member>[a-z0-9][a-z0-9_-]*): +(?P<sentence>.+)")


class UnreadError(Exception):
    """No brief: `gap` is the document's code, the message says why."""

    def __init__(self, gap: str, why: str):
        super().__init__(why)
        self.gap = gap


def named(crew: dict) -> str | None:
    return (crew.get("files") or {}).get("brief")


def _text(root: Path, value: str) -> str:
    if not isinstance(value, str):  # `crew.load` refuses it; a crew from elsewhere gets a gap
        raise UnreadError("failed", "files.brief is no string")
    try:
        path = (root / value).resolve()
        if root not in path.parents:
            raise UnreadError("failed", f"{value!r} is not inside the crew's repo")
        if not path.exists():
            raise UnreadError("missing", f"{value!r} is not there")
        if not path.is_file():
            raise UnreadError("failed", f"{value!r} is no file")
        with path.open("rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise UnreadError("failed", f"{value!r} is larger than {MAX_BYTES} bytes")
        return raw.decode("utf-8")
    except (OSError, RuntimeError, ValueError) as exc:  # RuntimeError: a loop of links
        raise UnreadError("failed", f"{value!r} is not read ({type(exc).__name__})") from None


def _committed(root: Path, path: str) -> date | None:
    """The day of the last commit of `path`; None without one."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "-1", "--format=%cs", "--", f":(literal){path}"],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        ).stdout.strip()
        return date.fromisoformat(out) if out else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _row(topic, member, line_no, source, day: date, line) -> dict:
    return {
        "topic": topic,
        "member": member,
        "line_no": line_no,
        "written_from": source,
        "date": day.isoformat(),
        "line": line,
    }


def _roles(crew_path: Path, crew: dict, root: Path, warnings: list) -> list:
    day = _committed(root, str(crew_path.resolve()))
    if day is None:
        warnings.append(f"{crew_path.name} has no commit: no lines on the roles")
        return []
    holds = {}
    for role, slug in (crew.get("roles") or {}).items():
        if role in crew_mod.ROLE_KEYS:
            holds.setdefault(slug, []).append(role)
    rows = []
    for slug, entry in crew_mod.members(crew).items():
        if slug not in holds:
            continue
        word = "roles" if len(holds[slug]) > 1 else "role"
        line = f"{entry.get('name') or slug} holds the {word} {', '.join(holds[slug])}."
        rows.append(_row("roles", slug, len(rows) + 1, crew_path.name, day, line))
    return rows


def _parse(number: int, line: str, topic: str, members: dict, today: date) -> tuple:
    """(the row, None) of one line of a list, else (None, what it lacks)."""
    found = LINE.fullmatch(line)
    if not found:
        return None, "needs a source and date at its end: (<source>, <YYYY-MM-DD>)"
    try:
        day = date.fromisoformat(found["date"])
    except ValueError:
        return None, f"{found['date']} is no date"
    if day > today + timedelta(days=1):  # a zone ahead of `today` may be a day further
        return None, f"{day} lies ahead"
    sentence, member = found["sentence"], None
    to = MEMBER.fullmatch(sentence)
    if to:
        if to["member"] not in members:
            return None, f"{to['member']!r} is no member of the crew"
        member, sentence = to["member"], to["sentence"]
    return _row(topic, member, number, found["source"].strip(), day, sentence), None


def _lines(text: str, members: dict, today: date, warnings: list) -> list:
    """The rows of the file. `topic`: a word of `TOPICS`, None before one, "" under another heading."""
    rows, topic = [], None
    for number, raw in enumerate(text.splitlines(), 1):
        line, row, why = raw.strip(), None, None
        if line.startswith("#"):
            title = line.lstrip("#").strip()
            topic = title if title in TOPICS else None
            if topic is None and line.startswith("##"):
                topic = ""
                why = f"{title!r} is no topic ({', '.join(TOPICS)}); its lines are left out"
        elif not line or line.startswith("<!--") or topic == "":
            continue
        elif not line.startswith("- "):
            why = "no line of a list" if topic else None
        elif topic is None:
            why = "under no topic"
        else:
            row, why = _parse(number, line, topic, members, today)
        if row:
            rows.append(row)
        if why:
            warnings.append(f"line {number}: {why}")
    return rows


def _age(root: Path, rows: list, today: date) -> list:
    """A warning for each old row (module docstring)."""
    out, changed = [], {}
    for row in rows:
        number, source, day = row["line_no"], row["written_from"], date.fromisoformat(row["date"])
        if (today - day).days > OLD_DAYS:
            out.append(f"line {number}: older than {OLD_DAYS} days ({day})")
        if source not in changed:
            path = (root / source).resolve()
            inside = root in path.parents and path.is_file()
            changed[source] = _committed(root, str(path)) if inside else None
        if changed[source] and changed[source] > day:
            out.append(
                f"line {number}: {source} changed on {changed[source]}, after the line ({day})"
            )
    return out


def read(crew_path: Path, crew: dict, today: date) -> tuple:
    """(rows, warnings) of the brief the crew file names; `UnreadError` where it cannot be read."""
    root = crew_path.resolve().parent.parent
    warnings: list = []
    rows = _lines(_text(root, named(crew)), crew_mod.members(crew), today, warnings)
    warnings += _age(root, rows, today)
    return rows + _roles(crew_path, crew, root, warnings), warnings


def main(argv=None, today: date | None = None) -> int:
    p = argparse.ArgumentParser(prog="crew_brief.py", description=__doc__.split("\n")[0])
    p.add_argument("--from", dest="start", default=".")
    args = p.parse_args(argv)
    try:
        path, crew = crew_mod.find_and_load(Path(args.start).resolve())
        if path is None:
            raise UnreadError("missing", f"no crew in {args.start}")
        if named(crew) is None:
            print("the crew file names no brief (files.brief)")
            return 0
        _rows, warnings = read(path, crew, today or datetime.now(timezone.utc).date())
    except (UnreadError, crew_mod.CrewError) as exc:
        print(f"crew_brief: {exc}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(warning)
    return 0


if __name__ == "__main__":
    sys.exit(main())
