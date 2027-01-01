#!/usr/bin/env python3
"""Appends rows to the /board delivery ledger (board-deliveries.jsonl), one JSON line each, and moves the
mark of the session that delivers.

Usage: deliveries.py append <file> <row-json> [<row-json> ...]
       deliveries.py mark <take|drop> <board file> <holder>

A row is either the deliverer's start, {"epoch": "<ts>"}, or one recipient's outcome of one
answer line: {"id", "answer_ts", "to", "role", "click_ts", "ts", "delivered"[, "reason"]}, with
role coordinator, asker, owner (the key's owner gets a copy), starter (a gone asker's starter), route or
asker_late (the asker, once it runs again). Every row is checked before any is written; then all go out in
one write on a file opened O_APPEND, so two writers each add whole lines and nothing already in
the file is rewritten. Never touches board.json or the answers file.

The mark is `<stem>-deliverer.json` beside the board: `holder` (a session id, null once handed back),
`since` and `expires`, MARK_S after the last `take`. `take` writes it, for the first time or again,
unless another holder's has not expired (one that ends further ahead than MARK_S was written by a
clock since set back, and is none); `drop` ends the holder's own. Both run under the board's
lock, so of two sessions that take it at once one gets it. Exit 3: it is another session's. When to
take it is hooks/board/lease.ts's.
"""

import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROLES = ("coordinator", "asker", "owner", "starter", "route", "asker_late")
MARK_S = 60  # lease.ts MARK_MS
TEXT_FIELDS = ("id", "answer_ts", "to", "click_ts", "ts")


def check(row):
    if not isinstance(row, dict):
        raise ValueError("a row is a JSON object")
    if set(row) == {"epoch"}:
        if not isinstance(row["epoch"], str) or not row["epoch"]:
            raise ValueError("epoch is a timestamp")
        return row
    allowed = set(TEXT_FIELDS) | {"role", "delivered", "reason"}
    extra = set(row) - allowed
    if extra:
        raise ValueError(f"unknown field(s): {', '.join(sorted(extra))}")
    for field in TEXT_FIELDS:
        if not isinstance(row.get(field), str):
            raise ValueError(f"{field} must be a string")
    if row.get("role") not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    if not isinstance(row.get("delivered"), bool):
        raise ValueError("delivered must be true or false")
    if "reason" in row and not isinstance(row["reason"], str):
        raise ValueError("reason must be a string")
    return row


def append(path, rows):
    data = "".join(json.dumps(check(r), ensure_ascii=False) + "\n" for r in rows)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, data.encode("utf-8"))
    finally:
        os.close(fd)


def _read_mark(path):
    """The mark in force as (holder, since, expires); a missing or torn file is none."""
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        expires = datetime.fromisoformat(got["expires"].replace("Z", "+00:00"))
        return got["holder"], got["since"], expires
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None, None, None


def mark(verb, board_file, holder, now=None):
    """Take (or renew) or drop the mark for `holder`; False when it is another session's."""
    folder = str(Path(__file__).resolve().parents[2] / "scripts")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import board  # noqa: PLC0415  (its lock; `append` runs without it)

    state = board.StateDir(board_file)
    path = state.board_path.with_name(f"{state.board_path.stem}-deliverer.json")

    def iso(ts):
        return ts.isoformat(timespec="milliseconds").replace("+00:00", "Z")

    with state.locked():
        # Read here: against a time from before the wait, the mark just written would lie too far ahead.
        now = now or datetime.now(timezone.utc)
        had, since, expires = _read_mark(path)
        if had != holder and (
            verb == "drop" or (had and now < expires <= now + timedelta(seconds=MARK_S))
        ):
            return False
        if verb == "drop":
            new = {"holder": None, "since": iso(now), "expires": iso(now)}
        else:
            until = iso(now + timedelta(seconds=MARK_S))
            # a start that lies ahead is from before the clock was set back, and counts as now
            new = {
                "holder": holder,
                "since": min(since, iso(now)) if had == holder else iso(now),
                "expires": until,
            }
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(new, fh)
        os.replace(tmp, path)
    return True


def main(argv):
    if len(argv) == 5 and argv[1] == "mark" and argv[2] in ("take", "drop"):
        return 0 if mark(*argv[2:]) else 3
    if len(argv) < 4 or argv[1] != "append":
        print("\n".join(__doc__.strip().splitlines()[3:5]), file=sys.stderr)
        return 2
    try:
        append(argv[2], [json.loads(r) for r in argv[3:]])
    except ValueError as err:
        print(f"deliveries.py: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
