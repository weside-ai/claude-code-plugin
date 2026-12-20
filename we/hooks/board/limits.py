#!/usr/bin/env python3
"""The load line of the /board header (docs/board.md § Limits), as one JSON line.

Runs the crew's `board.limits_command` (crew.py), which prints one JSON object:

  quota:  {ratio, window, age_s, why}   the quota's load normalised to 1 (its burn until the
                                         resets over the headroom left), null with `why` when unknown
  pod:    {ratio, sessions, max_sessions, age_s, why}   the sessions' memory over the usable memory,
                                         and how many sessions that memory holds
  resets: [{name, at}]                  the next quota resets, soonest first (`at` an ISO time)

and passes on the known fields. The load is the larger ratio, null while either is: a part whose
reading is missing or older than STALE_S shows `?` and its age, never a guess. Each reset gets a
`label` (weekday and time) in the crew's time zone.

Prints `{"off": true}` without a crew or without the setting (the header stays as it was),
`{"load": {…}}` on success, `{"error": "…"}` when the command fails, runs past TIMEOUT_S or prints
no JSON object.

Usage: limits.py --crew FILE
"""

from __future__ import annotations

import json
import math
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "scripts"))

import crew as crewlib

# Below the pane's own wait on this script, so a slow command ends here with an error line.
TIMEOUT_S = 15
STALE_S = 3_600
RESETS_SHOWN = 2


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _part(raw, fields: tuple[str, ...]) -> dict:
    """One ratio part: `ratio`, `age_s`, `why` and the named extra fields; a ratio whose reading is
    older than STALE_S turns null."""
    if not isinstance(raw, dict):
        return {"ratio": None, "why": "no reading"}
    out = {
        k: raw[k] for k in fields if _num(raw.get(k)) is not None or isinstance(raw.get(k), str)
    }
    ratio, age = _num(raw.get("ratio")), _num(raw.get("age_s"))
    out["ratio"] = ratio if ratio is not None and ratio >= 0 else None
    if age is not None:
        out["age_s"] = int(age)
    if out["ratio"] is not None and age is not None and age > STALE_S:
        out["ratio"] = None
        out["why"] = "reading stale"
    elif out["ratio"] is None:
        out["why"] = (
            raw["why"] if isinstance(raw.get("why"), str) and raw["why"].strip() else "no reading"
        )
    else:
        out.pop("why", None)
    return out


def _resets(raw, zone) -> list:
    out = []
    for r in raw if isinstance(raw, list) else []:
        if (
            not isinstance(r, dict)
            or not isinstance(r.get("name"), str)
            or not isinstance(r.get("at"), str)
        ):
            continue
        try:
            at = datetime.fromisoformat(r["at"].replace("Z", "+00:00"))
        except ValueError:
            continue
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        out.append(
            (
                at,
                {
                    "name": r["name"],
                    "at": r["at"],
                    "label": at.astimezone(zone).strftime("%a %H:%M"),
                },
            )
        )
    return [r for _at, r in sorted(out, key=lambda pair: pair[0])][:RESETS_SHOWN]


def load(printed: dict, zone=timezone.utc) -> dict:
    quota = _part(printed.get("quota"), ("window", "why"))
    pod = _part(printed.get("pod"), ("sessions", "max_sessions", "why"))
    ratios = [quota["ratio"], pod["ratio"]]
    return {
        "value": max(ratios) if None not in ratios else None,
        "quota": quota,
        "pod": pod,
        "resets": _resets(printed.get("resets"), zone),
    }


def argv_of(command: str, repo: Path) -> list[str] | None:
    """The command line split like a shell's (no shell runs it); a relative first word that names a
    file in the crew's repo counts from there."""
    try:
        argv = shlex.split(command)
    except ValueError:
        return None
    if not argv:
        return None
    if not argv[0].startswith("/") and "/" in argv[0] and (repo / argv[0]).is_file():
        argv[0] = str(repo / argv[0])
    return argv


def _command(crew_path: Path):
    """(argv, repo) of the crew's limits command, or the line to print instead."""
    try:
        crew = crewlib.load(crew_path)
    except crewlib.CrewError as exc:
        return {"error": f"crew: {exc}"}
    command = ((crew or {}).get("board") or {}).get("limits_command")
    if command is None:
        return {"off": True}
    repo = crew_path.resolve().parent.parent
    argv = argv_of(command, repo)
    return (argv, repo) if argv else {"error": "board.limits_command is no command line"}


def _printed(argv: list[str], repo: Path):
    """The command's JSON object, or the error line."""
    try:
        done = subprocess.run(
            argv, cwd=repo, capture_output=True, text=True, timeout=TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired:
        return {"error": f"limits command ran past {TIMEOUT_S} s"}
    except OSError as exc:
        return {"error": f"limits command: {exc.strerror or exc}"}
    if done.returncode != 0:
        tail = (done.stderr.strip().splitlines() or [""])[-1][:120]
        return {"error": f"limits command exit {done.returncode}" + (f": {tail}" if tail else "")}
    try:
        printed = json.loads(done.stdout)
    except ValueError:
        return {"error": "limits command printed no JSON"}
    return (
        printed
        if isinstance(printed, dict)
        else {"error": "limits command printed no JSON object"}
    )


def run(crew_path: Path) -> dict:
    command = _command(crew_path)
    if isinstance(command, dict):
        return command
    argv, repo = command
    printed = _printed(argv, repo)
    if set(printed) == {"error"}:
        return printed
    return {"load": load(printed, crewlib.time_zone(repo))}


def main(argv: list[str]) -> int:
    given = argv[1] if len(argv) >= 2 and argv[0] == "--crew" else None
    print(json.dumps(run(Path(given)) if given else {"off": True}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
