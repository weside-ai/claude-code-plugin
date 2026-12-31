"""The one listing by which `board.py` and the crew document find a session: `claude agents` under
the default config folder and under every claude-swap profile, which lists only its own."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import claude_home
import crew_view
import worker_launch as wl
import worker_supervisor


def profile_tag(folder: Path) -> str:
    """A profile's name in a log or a file: its folder's holds the account's address."""
    number = re.match(r"\d+-", folder.name)
    digest = hashlib.sha256(folder.name.encode("utf-8", "surrogateescape")).hexdigest()[:8]
    return f"{number.group(0) if number else ''}{digest}"


def _asked(env: dict, stderr: bool = False) -> list | str:
    """What `claude agents --json` lists in `env`; a text says why that is not known. Rows of which
    none is an object are no listing: read as empty they would say that nobody runs. The program's
    own words only with `stderr`: a profile's may name its account."""
    try:
        out = subprocess.run(
            ["claude", "agents", "--json"],
            capture_output=True,
            text=True,
            check=False,
            timeout=wl.AGENTS_TIMEOUT_S,
            env=env,
        )
        rows = json.loads(out.stdout) if out.returncode == 0 else None
    except subprocess.TimeoutExpired:
        return f"timed out after {wl.AGENTS_TIMEOUT_S} s"
    except (OSError, ValueError) as exc:
        return type(exc).__name__
    if not isinstance(rows, list) or (rows and not any(isinstance(r, dict) for r in rows)):
        words = f": {out.stderr.strip()}" if stderr else ""
        return f"exited {out.returncode}{words}" if out.returncode else "printed no list"
    return rows


def profile_rows(folder: Path) -> list | str:
    """The sessions `claude agents` lists under one profile; a text says why they are not known."""
    return _asked({**wl.claude_env(), "CLAUDE_CONFIG_DIR": str(folder)})


def default_rows() -> list:
    """The default listing as it came, a row of another shape included (`whole`). Not
    `worker_launch.sessions`, which drops such a row and takes an answer without any usable row as not
    read. Raises `LaunchError`."""
    rows = _asked(wl.claude_env(), stderr=True)
    if isinstance(rows, str):
        raise wl.LaunchError(f"claude agents --json {rows}")
    return rows


def profile_listed(rows) -> list:
    """The rows of an extra profile that count; none of a value of another shape."""
    found = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    return [r for r in found if r.get("status") and r.get("sessionId")]


def whole(rows: list) -> bool:
    """Whether every live session of an answer can be used: a row left out hides one."""
    used = profile_listed(rows)
    return all(isinstance(r, dict) and (r in used or not worker_supervisor.lives(r)) for r in rows)


def profiles_told() -> bool:
    """Whether the folder of the profiles can be read; without claude-swap there is none to read."""
    try:
        next(claude_home.swap_sessions().iterdir(), None)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def listings() -> tuple[list, dict]:
    """(the default listing, `{profile tag: its rows or why not}`). All are asked at the same time,
    within one limit; `claude agents` lists a session only under its own config folder."""
    folders = claude_home.swap_profiles()
    with ThreadPoolExecutor(max_workers=len(folders) or 1) as pool:
        asked = {profile_tag(f): pool.submit(profile_rows, f) for f in folders}
        rows = default_rows()
    return rows, {tag: job.result() for tag, job in asked.items()}


def add_profile_rows(rows: list, found: list) -> list:
    """Appends to `rows` the live sessions of `found` it does not have; returns their ids."""
    there = {str(r.get("sessionId")) for r in crew_view.live_rows(rows)}
    added = []
    for row in crew_view.live_rows(profile_listed(found)):
        sid = str(row["sessionId"])
        if sid not in there:
            there.add(sid)
            rows.append(row)
            added.append(sid)
    return added


def all_sessions() -> list[dict]:
    """The default listing with the sessions only a profile of its own lists: the one listing by which
    `board.py` and the crew document find a session."""
    rows, profiles = listings()
    rows = [r for r in rows if isinstance(r, dict)]
    for found in profiles.values():
        add_profile_rows(rows, found)
    return rows
