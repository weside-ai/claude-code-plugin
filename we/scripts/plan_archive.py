#!/usr/bin/env python3
"""Move a closed epic's finished story plans to `docs/plans/_archive/`.

Usage (from the repo of the epic plan):

  plan_archive.py <epic plan> [--board FILE] [--remote origin] [--branch <default>]

Reads everything from `<remote>/<default>`, moves with `git mv` (content unchanged) in a detached
scratch worktree and lands the commit with `plan_push.py` under `plans.land: push`. Otherwise, or
when `plan_push.py` does not land it, the scratch tree stays and is named: take the PR way of
`references/plan-commit.md` step 5 there (exit 4 of `plan_push.py`: no route).

A story plan whose `epic:` names the epic (its `ticket:` or file stem) stays, with its reason, when

- its ticket is not Done: the ticket snapshot's status, else the board's last state of the key;
- a file outside `docs/` names its path;
- a story plan of a ticket that is not Done has it in `depends_on`;
- an open PR changes it, or the open PRs of a GitHub repo cannot be read;
- `_archive/` already holds a file of that name.

A plan that stays is no failure. Exit 0 landed or nothing to move; 2 on an unreadable epic plan or
a failed git command; 3 committed and not landed (the PR way); else `plan_push.py`'s exit code.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "command_center"))

import board as board_mod  # noqa: E402
import epic_state  # noqa: E402
import plan_push  # noqa: E402
import ready_gate  # noqa: E402
import ticket_snapshot as snap  # noqa: E402

PLANS = "docs/plans"
ARCHIVE = f"{PLANS}/_archive"
NOT_LANDED = 3


class ArchiveError(Exception):
    pass


def git(top: Path, *args: str, ok: tuple = (0,)) -> str:
    out = subprocess.run(
        ["git", "-C", str(top), *args], capture_output=True, text=True, check=False
    )
    if out.returncode not in ok:
        raise ArchiveError(f"git {args[0]}: {(out.stderr or out.stdout).strip()}")
    return out.stdout


def key_of(name: str, text: str) -> str:
    meta = epic_state.frontmatter(text)
    return str(meta.get("story") or meta.get("ticket") or name[: -len("-story.md")])


def done_check(board_arg: str | None):
    """`key -> bool`: a fresh ticket snapshot decides for the keys it holds, else the board."""
    board, crew = snap.locate(board_arg)
    if board is None:
        return lambda _key: False
    crew = crew or {}
    last = board_mod.StateDir(str(board)).last_rows()
    stale = float((crew.get("flow") or {}).get("tickets_stale_min") or 45)
    stories, _epics, _line, fresh = snap.read_records(
        snap.path_for(board), dt.datetime.now(dt.timezone.utc), stale
    )

    def done(key: str) -> bool:
        if fresh and key in stories:
            was = (last.get(key) or {}).get("to")
            return board_mod.crew_mod.state_of_status(crew, stories[key]["status"], was) == "done"
        return (last.get(key) or {}).get("to") == "done"

    return done


def open_pr_files(top: Path, remote: str) -> dict[str, int] | None:
    """`{path: PR number}` over the open PRs; empty without a GitHub remote, None when unreadable."""
    url = git(top, "remote", "get-url", remote).strip()
    found = plan_push.GITHUB_REPO.search(url)
    if not found:
        return {}
    repo = found.group(1)

    def gh(*args: str) -> str:
        out = subprocess.run(
            ["gh", *args], capture_output=True, text=True, check=False, timeout=60
        )
        if out.returncode != 0:
            raise ArchiveError(out.stderr.strip())
        return out.stdout

    files: dict[str, int] = {}
    try:
        prs = json.loads(
            gh(
                "pr",
                "list",
                "--repo",
                repo,
                "--state",
                "open",
                "--limit",
                "1000",
                "--json",
                "number",
            )
        )
        for pr in prs:
            number = pr["number"]
            # `gh pr list --json files` stops at 100 files; the API pages through all of them
            listed = gh(
                "api",
                "--paginate",
                f"repos/{repo}/pulls/{number}/files",
                "--jq",
                ".[] | .filename, .previous_filename // empty",
            )
            for path in listed.splitlines():
                files[path] = number
    except (ArchiveError, OSError, ValueError, subprocess.SubprocessError):
        return None
    return files


def plan(top: Path, base: str, epic: Path, done, prs: dict[str, int] | None) -> tuple:
    """`(names to move, {name: reason it stays})` of the epic's story plans on `base`."""
    try:
        epic_text = epic.read_text(encoding="utf-8")
    except OSError as exc:
        raise ArchiveError(f"{epic}: unreadable ({type(exc).__name__})") from exc
    names = {epic.name[: -len(".md")], epic.name[: -len("-epic.md")]}
    ticket = str(epic_state.frontmatter(epic_text).get("ticket") or "")
    if ticket and ticket != "null":
        names.add(ticket)

    listed = git(top, "ls-tree", "--name-only", base, f"{PLANS}/").splitlines()
    texts = {
        Path(rel).name: git(top, "show", f"{base}:{rel}")
        for rel in listed
        if rel.endswith("-story.md")
    }
    archived = {
        Path(rel).name
        for rel in git(top, "ls-tree", "--name-only", base, f"{ARCHIVE}/").splitlines()
    }
    move, stay = [], {}
    for name, text in sorted(texts.items()):
        if str(epic_state.frontmatter(text).get("epic") or "") not in names:
            continue
        key = key_of(name, text)
        path = f"{PLANS}/{name}"
        waiting = [
            other
            for other_name, body in sorted(texts.items())
            if other_name != name
            and key
            in [
                k.split("/")[-1]
                for k in ready_gate.inline_list(ready_gate.frontmatter(body).get("depends_on"))
            ]
            and not done(other := key_of(other_name, body))
        ]
        if not done(key):
            stay[name] = f"ticket {key} is not Done"
        elif waiting:
            stay[name] = f"depends_on of the open story {', '.join(waiting)}"
        elif name in archived:
            stay[name] = f"{ARCHIVE}/{name} exists already"
        elif prs is None:
            stay[name] = "open PRs not readable"
        elif path in prs:
            stay[name] = f"open PR #{prs[path]} changes it"
        else:
            hits = git(
                top,
                "grep",
                "-l",
                "-F",
                f"plans/{name}",
                base,
                "--",
                ".",
                ":(exclude)docs",
                ok=(0, 1),
            ).splitlines()
            if hits:
                stay[name] = f"named by {hits[0][len(base) + 1 :]}"
            else:
                move.append(name)
    return move, stay


def land(top: Path, remote: str, branch: str, move: list[str], stem: str) -> int:
    base = f"{remote}/{branch}"
    scratch = Path(tempfile.mkdtemp(prefix="plan-archive-")) / "tree"
    git(top, "worktree", "add", "--quiet", "--no-checkout", "--detach", str(scratch), base)
    try:
        git(scratch, "reset", "--quiet", "--hard")
        (scratch / ARCHIVE).mkdir(exist_ok=True)
        for name in move:
            git(scratch, "mv", f"{PLANS}/{name}", f"{ARCHIVE}/{name}")
        git(scratch, "commit", "--quiet", "-m", f"docs(plans): archive the story plans of {stem}")
    except (ArchiveError, OSError):
        # only renames of committed files are in this tree: nothing is lost
        git(top, "worktree", "remove", "--force", str(scratch))
        raise
    shown = git(top, "show", f"{base}:.weside/config.json", ok=(0, 128))
    try:
        way = (json.loads(shown or "{}").get("plans") or {}).get("land")
    except (ValueError, AttributeError):
        way = None
    if way != "push":
        print(f"committed, not landed (plans.land is not push); PR way from {scratch}")
        return NOT_LANDED
    done = subprocess.run(
        [
            sys.executable,
            str(_HERE / "plan_push.py"),
            "--remote",
            remote,
            "--branch",
            branch,
        ],
        cwd=scratch,
        check=False,
    )
    if done.returncode != 0:
        print(f"not landed; the commit stays in {scratch}", file=sys.stderr)
        return done.returncode
    git(top, "worktree", "remove", str(scratch))
    scratch.parent.rmdir()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plan_archive.py", description=__doc__.split("\n")[0])
    parser.add_argument("epic", type=Path)
    parser.add_argument("--board")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--branch")
    args = parser.parse_args(argv)
    try:
        epic = args.epic.resolve()
        top = Path(git(epic.parent, "rev-parse", "--show-toplevel").strip())
        head = git(
            top, "symbolic-ref", "--short", f"refs/remotes/{args.remote}/HEAD", ok=(0, 1, 128)
        )
        branch = args.branch or head.strip().partition("/")[2] or "main"
        git(top, "fetch", "--quiet", args.remote, branch)
        base = f"{args.remote}/{branch}"
        move, stay = plan(top, base, epic, done_check(args.board), open_pr_files(top, args.remote))
        for name, reason in stay.items():
            print(f"stays: {name}: {reason}")
        if not move:
            print("no story plan to archive")
            return 0
        print(f"archiving: {', '.join(move)}")
        sys.stdout.flush()
        return land(top, args.remote, branch, move, epic.name[: -len("-epic.md")])
    except ArchiveError as exc:
        print(f"plan_archive: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
