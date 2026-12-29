#!/usr/bin/env python3
"""Which weside circle a directory belongs to: the one place that decides it.

Usage:
  crew_circle.py of [DIR]     the circle's number of DIR (default the cwd), exit 1 when it has none
  crew_circle.py ask [DIR]    for `/we:setup`: one JSON object `{ask, why, current, circles}`; `ask`
                              is true only where a choice leads somewhere (below)

A crew's sessions, questions and state texts leave the machine for the circle this module names and
for no other (`command_center/crew_document.py`), so a wrong answer here shows one circle's work in
another. Every doubt therefore ends in "no circle", which sends nothing. (One exception to the rule below, for a member's
state text alone: `text_circle`.)

The rule. The repo names its circle in `.weside/config.json`, `weside.circle_id`, a bare number. It
opens nothing: only the circle's creator may write to its board. What counts is the repo's **main
checkout** (`checkout_of`), never the worktree a session stands in: a branch cut
before the key was set would lose it. A `.weside/config.json` there ends the search, with the key or
without it. Only a checkout without that file, or a folder that is no repo, takes the nearest one
above. A file that cannot be read, or whose `circle_id` is there and no positive
number, ends the search too and raises `CircleUnreadableError`: a caller
that keeps a document must not read a half-written file as "this repo left its circle".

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

CONFIG = Path(".weside") / "config.json"
FOLDER = "crew"  # below the crew's state directory: every file plugin and CLI share
LOCK = "collector.lock"
CLI = "weside"
CLI_TIMEOUT_S = 20


class CircleUnreadableError(Exception):
    """The config that decides exists and cannot be read; the message names the file."""


def checkout_of(cwd: str | Path) -> Path:
    """The main checkout of the repo `cwd` lies in; `cwd` itself where there is no repo. Read from
    the `.git` marks and not asked of git, whose answer an inherited `GIT_DIR` bends. A linked
    worktree that no main checkout stands behind (a submodule's, a bare repo's, a removed one's)
    answers with its own root, which `circle_of` then refuses to place."""
    here = Path(cwd).expanduser().resolve()
    root, linked, gitdir = _repo(here)
    if not linked:
        return root or here
    common = gitdir.parent.parent if gitdir else None
    return common.parent if common and common.name == ".git" and common.is_dir() else root


def _repo(folder: Path) -> tuple:
    """(root, whether it is a linked worktree, its git dir) of the checkout `folder` lies in; the
    root is None in no repo. A mark that cannot be read or leads nowhere counts as linked, to a git
    dir of None."""
    for root in (folder, *folder.parents):
        mark = root / ".git"
        if mark.is_dir():
            return root, False, mark
        if mark.is_file():
            try:
                named = mark.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
            except (OSError, UnicodeDecodeError):
                return root, True, None
            gitdir = (root / named).resolve()
            if not named or not gitdir.is_dir():
                return root, True, None
            return root, gitdir.parent.name == "worktrees", gitdir
    return None, False, None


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


def circle_of(cwd: str | Path | None) -> int | None:
    """The circle of the repo `cwd` lies in, None without one (module docstring § The rule)."""
    if not cwd:
        return None
    here = Path(cwd).expanduser()
    if not here.is_absolute() or not here.is_dir():
        return None  # a removed worktree says nothing about its repo any more
    start = checkout_of(here)
    if _repo(start)[1]:
        raise CircleUnreadableError(f"{start}: a worktree without a main checkout")
    if not (start / CONFIG).is_file():
        start = next((d for d in start.parents if (d / CONFIG).is_file()), None)
        if start is None:
            return None
    path = start / CONFIG
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CircleUnreadableError(f"{path}: {type(exc).__name__}") from None
    block = data.get("weside", {}) if isinstance(data, dict) else None
    if isinstance(block, dict) and "circle_id" not in block:
        return None
    number = block.get("circle_id") if isinstance(block, dict) else None
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise CircleUnreadableError(f"{path}: weside.circle_id is no circle's number")
    return number


def text_circle(checkout: str | Path, crew_file: Path) -> tuple[int | None, str]:
    """(the circle a state text written in `checkout` goes to, "") for a member of the crew of
    `crew_file`, or (None, why it goes to none). The repo's own circle comes first; a repo of this
    crew that names none takes the circle of the repo that holds the crew file. Only for the state
    text: sessions, lines and questions go by `circle_of` alone. Raises `CircleUnreadableError`
    where that cannot be told right now, so what was sent stays."""
    here = Path(checkout).expanduser()
    if not here.is_dir():
        raise CircleUnreadableError(f"{here}: the folder is gone")
    own = circle_of(here)
    start = checkout_of(here)
    try:
        found = crew_mod.find(start)
        if found is None:
            if own is not None:
                return own, ""
            if crew_mod.declaring_root(start) is not None:
                raise CircleUnreadableError(f"{start}: the crew file it points to is not there")
            return None, f"{start} belongs to no crew and names no circle"
        crew_file = Path(crew_file).resolve()
        if found.resolve() != crew_file and crew_mod.crew_id(found) != crew_mod.crew_id(crew_file):
            return None, f"{start} belongs to another crew"
    except (crew_mod.CrewError, OSError) as exc:
        raise CircleUnreadableError(f"{start}: {exc}") from None
    if own is not None:
        return own, ""
    home = checkout_of(crew_file.parent)
    number = circle_of(home)
    return number, "" if number is not None else f"neither {start} nor {home} names a circle"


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
