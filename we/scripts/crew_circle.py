#!/usr/bin/env python3
"""Which weside circle a directory belongs to: the one place that decides it.

Usage:
  crew_circle.py of [DIR]     the circle's number of DIR (default the cwd), exit 1 when it has none
  crew_circle.py ask [DIR]    for `/we:setup`: one JSON object `{ask, why, current, circles}`; `ask`
                              is true only where a choice leads somewhere (below)

A crew's sessions, questions and state texts leave the machine for the circle this module names and
for no other (`command_center/crew_document.py`), so a wrong answer here shows one circle's work in
another. Every doubt therefore ends in "no circle", which sends nothing.

The rule. A folder has the circle of its crew (`crew_lookup.py` tells which), and the crew's one main
repo names it: `weside.circle_id` in its `.weside/config.json`, a bare number. The same key in any
other repo is not read. It opens nothing: only the circle's creator may write to its board. Asked is
the repo's **main checkout** (`crew_lookup.checkout_of`), never the worktree a session stands in: a
branch cut before the key was set would lose it. Without a crew, or without the key, there is no
circle. Where it cannot be told, `CircleUnreadableError` is raised: the crew is in doubt (also while
one main repo of the directory cannot be read), or the config that decides cannot be read or holds
no positive number. A caller that keeps a document must not read a half-written file as "this repo left
its circle".

`asker_checkout` is what `board.py` writes beside a question: both outlive their session, so the
place they were written in is kept, not the session. `carries` keeps a board line, which goes over
to the next session of its name, from taking one circle's text into another.

`ask`. A question whose answer nothing would ever fill is not asked: the collector has to run on
this machine (its lock is held), the `weside` CLI has to be there, and its login has to list the
person's circles. In that order, so a machine without a collector starts no program. The default
circle is never offered: weside refuses a board in it.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import crew as crew_mod  # noqa: E402
import crew_lookup  # noqa: E402
from crew_lookup import checkout_of  # noqa: E402

CONFIG = Path(".weside") / "config.json"
FOLDER = "crew"  # below the crew's state directory: every file plugin and CLI share
LOCK = "collector.lock"
CLI = "weside"
CLI_TIMEOUT_S = 20


class CircleUnreadableError(Exception):
    """It cannot be told right now; the message names what could not be read."""


def carries(old: str | None, new: str | None) -> bool:
    """Whether what a session wrote in the folder `old` may go on under its name in `new`: only
    within one circle. An `old` nobody can place carries on only where no circle is named."""
    if old == new:
        return True
    try:
        here = circle_of(new) if new and Path(new).is_dir() else None
        if not old or not Path(old).is_dir():
            return here is None
        return circle_of(old) == here
    except CircleUnreadableError:
        return False


def asker_checkout(rows: list, lines: list, env=None) -> str | None:
    """The main checkout the asking session works in, for `board.py ask`: from the directory
    `claude agents --json` lists for it (`rows`), else its board line's (`lines`); the shell may stand in
    another repo. None when neither names the session: the crew document then waits for a listing
    that does. Without a session (a person's own shell) the shell's directory counts."""
    sid = (os.environ if env is None else env).get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        return str(checkout_of(Path.cwd()))
    places = [r.get("cwd") for r in rows if isinstance(r, dict) and r.get("sessionId") == sid]
    places += [x.get("cwd") for x in lines if isinstance(x, dict) and x.get("session_id") == sid]
    place = next((p for p in places if isinstance(p, str) and p), None)
    return str(checkout_of(place)) if place else None


def crew_of(cwd: str | Path) -> Path | None:
    """The crew file whose circle may have what is done in the folder `cwd`, None without a crew.
    Raises `CircleUnreadableError` where only the role could be told."""
    answer = crew_lookup.lookup(checkout_of(cwd))
    if answer.kind == crew_lookup.UNKNOWN or not answer.sure:
        raise CircleUnreadableError(answer.why)
    return answer.path


def circle_of(cwd: str | Path | None) -> int | None:
    """The circle of the crew the folder `cwd` belongs to, None without one (module docstring § The
    rule)."""
    if not cwd:
        return None
    here = Path(cwd).expanduser()
    if not here.is_absolute() or not here.is_dir():
        return None  # a removed worktree says nothing about its repo any more
    crew_file = crew_of(here)
    return named_in(crew_file.parent.parent) if crew_file else None


def named_in(repo: Path) -> int | None:
    """The circle the main checkout of `repo` names in its config, None without the key."""
    home = checkout_of(repo)
    if crew_lookup.repo_of(home)[1]:
        raise CircleUnreadableError(f"{home}: a worktree without a main checkout")
    path = home / CONFIG
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise CircleUnreadableError(f"{path}: {type(exc).__name__}") from None
    block = data.get("weside", {}) if isinstance(data, dict) else None
    if isinstance(block, dict) and "circle_id" not in block:
        return None
    number = block.get("circle_id") if isinstance(block, dict) else None
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise CircleUnreadableError(f"{path}: weside.circle_id is no circle's number")
    return number


def folder(state_dir: Path) -> Path:
    return Path(state_dir) / FOLDER


def collector_runs(state_dir: Path) -> bool:
    """Whether a collector holds its lock in this state directory."""
    try:
        fd = os.open(str(folder(state_dir) / LOCK), os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(fd)
    return False


def _circles() -> list[dict] | None:
    """The person's own circles but the default one, `{id, name}`; None when the CLI is missing,
    not logged in or does not answer. Nothing of its output is passed on but the two fields."""
    if shutil.which(CLI) is None:
        return None
    try:
        out = subprocess.run(
            [CLI, "circles", "list", "--json"],
            capture_output=True,
            text=True,
            timeout=CLI_TIMEOUT_S,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        data = json.loads(out.stdout) if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    rows = data.get("circles") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return None
    return [
        {"id": r["id"], "name": str(r.get("name") or "")}
        for r in rows
        if isinstance(r, dict) and isinstance(r.get("id"), int) and r.get("is_default") is False
    ]


def may_ask(cwd: str | Path | None = None) -> dict:
    """What `/we:setup` needs to ask its circle question, or why it does not ask. A repo another
    main repo lists is never asked: that one names the circle."""
    here = Path(cwd or Path.cwd())
    out: dict = {"ask": False, "why": "", "current": None, "circles": []}
    answer = crew_lookup.lookup(here)
    if answer.kind == crew_lookup.UNKNOWN:
        return {**out, "why": f"the crew cannot be told: {answer.why}"}
    if answer.listed:
        return {
            **out,
            "why": f"the crew's main repo names the circle: {answer.path.parent.parent}",
        }
    try:
        crew_path, crew = crew_mod.find_and_load(here)
    except crew_mod.CrewError:
        crew_path, crew = None, None
    if not collector_runs(crew_mod.state_dir(crew_path, crew)):
        return {**out, "why": "no collector runs on this machine"}
    circles = _circles()
    if circles is None:
        return {**out, "why": f"the {CLI} CLI is missing or not logged in"}
    with contextlib.suppress(CircleUnreadableError):
        out["current"] = named_in(here)
    return {**out, "ask": True, "circles": circles}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="crew_circle.py", description=__doc__.split("\n")[0])
    p.add_argument("verb", choices=("of", "ask"))
    p.add_argument("dir", nargs="?", default=".")
    args = p.parse_args(argv)
    here = Path(args.dir).resolve()
    if args.verb == "ask":
        print(json.dumps(may_ask(here), ensure_ascii=False))
        return 0
    try:
        number = circle_of(here)
    except CircleUnreadableError as exc:
        print(f"crew_circle: {exc}", file=sys.stderr)
        return 1
    if number is None:
        print(f"crew_circle: {here} names no circle", file=sys.stderr)
        return 1
    print(number)
    return 0


if __name__ == "__main__":
    sys.exit(main())
