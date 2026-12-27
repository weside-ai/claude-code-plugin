#!/usr/bin/env python3
"""Which weside circle a directory belongs to: the one place that decides it.

Usage:
  crew_circle.py of [DIR]     the circle's number of DIR (default the cwd), exit 1 when it has none
  crew_circle.py ask [DIR]    for `/we:setup`: one JSON object `{ask, why, current, circles}`; `ask`
                              is true only where a choice leads somewhere (below)

A crew's sessions, questions and state texts leave the machine for the circle this module names and
for no other (`command_center/crew_document.py`), so a wrong answer here shows one circle's work in
another. Every doubt therefore ends in "no circle", which sends nothing.

The rule. The repo names its circle in `.weside/config.json`, `weside.circle_id`, a bare number. It
opens nothing: only the circle's creator may write to its board. What counts is the repo's **main
checkout** (`context_load.main_worktree`), never the worktree a session stands in: a branch cut
before the key was set would lose it. A `.weside/config.json` there ends the search, with the key or
without it. Only a checkout without that file, or a folder that is no repo, takes the nearest one
above. A file that cannot be read ends the search too and raises `CircleUnreadableError`: a caller
that keeps a document must not read a half-written file as "this repo left its circle".

`checkout_of` is what `board.py` writes beside a question: both outlive their session, so the place
they were written in is kept, not the session.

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
import context_load  # noqa: E402  (owns `main_worktree`)
import crew as crew_mod  # noqa: E402

CONFIG = Path(".weside") / "config.json"
FOLDER = "crew"  # below the crew's state directory: every file plugin and CLI share
LOCK = "collector.lock"
CLI = "weside"
CLI_TIMEOUT_S = 20


class CircleUnreadableError(Exception):
    """The config that decides exists and cannot be read; the message names the file."""


def checkout_of(cwd: str | Path) -> Path:
    """The main checkout of the repo `cwd` lies in; `cwd` itself where there is no repo. A linked
    worktree whose main checkout git does not name (a submodule's, a bare repo's, a git that failed)
    answers with its own root, which `circle_of` then refuses to place."""
    here = Path(cwd).expanduser().resolve()
    tree, gitdir = _linked(here)
    main = context_load.main_worktree(here).resolve()
    if tree and (gitdir is None or gitdir.parent.parent != (main / ".git").resolve()):
        return tree
    return main


def _linked(folder: Path) -> tuple:
    """(root, git dir) of the linked worktree `folder` lies in, read without git; (None, None) in
    a main checkout, a submodule's own one or no repo. A git dir that cannot be read is None."""
    for root in (folder, *folder.parents):
        mark = root / ".git"
        if mark.is_dir():
            return None, None
        if mark.is_file():
            try:
                named = mark.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
            except (OSError, UnicodeDecodeError):
                return root, None
            gitdir = (root / named).resolve()
            return (root, gitdir) if gitdir.parent.name == "worktrees" else (None, None)
    return None, None


def circle_of(cwd: str | Path | None) -> int | None:
    """The circle of the repo `cwd` lies in, None without one (module docstring § The rule)."""
    if not cwd:
        return None
    here = Path(cwd).expanduser()
    if not here.is_absolute() or not here.is_dir():
        return None  # a removed worktree says nothing about its repo any more
    start = checkout_of(here)
    if _linked(start)[0]:
        raise CircleUnreadableError(f"{start}: git does not name its main checkout")
    if not (start / CONFIG).is_file():
        # git answers from a subfolder too: the checkout's own file comes first, then the folders
        # above it. A submodule's `main_worktree` is the folder itself, so its root comes by the walk.
        start = next((d for d in start.parents if (d / CONFIG).is_file()), None)
        if start is None:
            return None
    path = start / CONFIG
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CircleUnreadableError(f"{path}: {type(exc).__name__}") from None
    block = data.get("weside") if isinstance(data, dict) else None
    number = block.get("circle_id") if isinstance(block, dict) else None
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        return None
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
    """What `/we:setup` needs to ask its circle question, or why it does not ask."""
    here = Path(cwd or Path.cwd())
    out: dict = {"ask": False, "why": "", "current": None, "circles": []}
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
        out["current"] = circle_of(here)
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
