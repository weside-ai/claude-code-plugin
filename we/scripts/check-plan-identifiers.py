#!/usr/bin/env python3
"""Every identifier a plan names as existing must exist on the base branch.

    check-plan-identifiers.py <plan.md> [--ref origin/<default>]

Reads the plan's inline code spans (fenced blocks skipped) that look like code: a path with a
`/` and an extension or a trailing `/`, or a name with `_`, `.`, `::` or camelCase. A span
followed by `(new)` (the plan builds it) or `(other repo)` is skipped. A path must exist in the tree of `--ref`
(default: origin's default branch), also as the tail of a longer path; a name must occur
in a file there (`git grep`). Misses print as `missing: <token> (line <n>)`, exit 1: strike
the claim or mark it `(new)`. A span marked `(new)` or `(not on main)` that already exists on
`--ref` outside `docs/plans/`, as a whole word (`send_email` is not `send_email_batch`), prints
`exists: <token> (line <n>): marked new, already on <ref>`, exit 1: a plan update builds on what main
carries now, never a second copy; a name a commit naming the plan's own story key added (the story
merged, file `<KEY>-story.md`) is no such hit. Exit 2 on a git error.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import crew  # noqa: E402
import risk_runner  # noqa: E402

SPAN = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
NEW = re.compile(r"^\s*\((new|other repo|not on main)\)")
MARKED_NEW = re.compile(r"^\s*\((new|not on main)\)")
PLACEHOLDER = re.compile(r"[\s<>*?{}\[\]$|=@'\"\\…]|://|^-|^~|^/")
PATH = re.compile(r"^[\w.-]+(/[\w.-]+)*(/|\.[A-Za-z0-9]{1,5})$")
NAME = re.compile(r"^[A-Za-z_][\w]*(\.[A-Za-z_]\w*)*$")


def _git(args: list[str]) -> str:
    out = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or f"git {' '.join(args)} failed")
    return out.stdout


def _code_like(token: str) -> bool:
    return "_" in token or "." in token or bool(re.search(r"[a-z][A-Z]", token))


def claims(text: str, marked: bool = False) -> list[tuple[str, int]]:
    """(token, line) for every span the plan treats as existing code; with ``marked`` every
    span it marks `(new)` or `(not on main)` instead."""
    found, fenced = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        for match in SPAN.finditer(line):
            after = line[match.end() :]
            if (not MARKED_NEW.match(after)) if marked else NEW.match(after):
                continue
            token = re.sub(r"(::.*|:\d+(-\d+)?|\(\)|\[\w*\])$", "", match.group(1).strip()).rstrip(
                ".,;:"
            )
            if not token or PLACEHOLDER.search(token):
                continue
            if ("/" in token and PATH.match(token)) or (
                "/" not in token and NAME.match(token) and _code_like(token) and len(token) > 3
            ):
                found.append((token, number))
    return found


def _default_ref() -> str:
    return risk_runner.default_ref(".", risk_runner.plain_git) or "origin/main"


def missing(
    found: list[tuple[str, int]], ref: str, code_only: bool = False
) -> list[tuple[str, int]]:
    """The claims absent from ``ref``; ``code_only`` leaves `docs/plans/` out of the name search,
    so a committed plan never proves its own `(new)` names exist."""
    spec = ["--", ".", ":(exclude)docs/plans"] if code_only else ["--"]
    paths: set[str] = set()
    for f in _git(["ls-tree", "-r", "--name-only", ref]).splitlines():
        parts = f.split("/")
        for end in range(1, len(parts) + 1):
            for start in range(end):
                paths.add("/".join(parts[start:end]))
    absent = _absent_names({t for t, _ in found if "/" not in t}, ref, spec, whole_word=code_only)
    return [
        (token, line)
        for token, line in found
        if (token.rstrip("/").removeprefix("./") not in paths if "/" in token else token in absent)
    ]


def _absent_names(names: set[str], ref: str, spec: list[str], whole_word: bool) -> set[str]:
    """The ``names`` no file on ``ref`` holds, in one pass over the tree: on a large repo a pass per
    name costs seconds each. Git prints the whole lines (`-a`: of binary files too) and the names
    are looked up in them here, since `-o` prints only one of two overlapping names and `-w` drops
    a name whose longer neighbour ends inside a word."""
    if not names:
        return set()
    any_name = "|".join(re.escape(n) for n in sorted(names))
    out = subprocess.run(
        ["git", "grep", "-h", "-a", "-E", "-e", any_name, ref, *spec],
        capture_output=True,
        check=False,
    )
    if out.returncode not in (0, 1):  # 1 is "no hit"; an error read as one passes every (new) name
        raise RuntimeError(out.stderr.decode(errors="replace").strip() or "git grep failed")
    lines = out.stdout

    def held(name: str) -> bool:
        raw = name.encode()
        if not whole_word:
            return raw in lines
        # `send_email` is not on main because `send_email_batch` is
        return re.search(rb"(?<!\w)" + re.escape(raw) + rb"(?!\w)", lines) is not None

    return {n for n in names if not held(n)}


KEY = re.compile(rf"^({crew.DEFAULTS['naming']['key']})-")


def story_commits(ref: str, key: str | None) -> list[str]:
    """The commits on ``ref`` outside `docs/plans/` whose message names the story key."""
    if not key:
        return []
    spec = ["--", ".", ":(exclude)docs/plans"]
    out = subprocess.run(
        ["git", "log", ref, "-z", "--format=%H%n%B", "-F", f"--grep={key}", *spec],
        capture_output=True,
        text=True,
        check=False,
    )
    exact = re.compile(crew.whole_key(key))
    commits = [c.partition("\n") for c in out.stdout.split("\0")]
    return [sha for sha, _, message in commits if exact.search(message)]


def built_by_story(token: str, commits: list[str]) -> bool:
    """One of the story's own ``commits`` added ``token``: the story merged and built its `(new)`
    name, so the plan is right, not stale. Only these commits are diffed: `-S` over the whole
    history costs a large repo most of a minute per name."""
    if not commits:
        return False
    spec = ["--", ".", ":(exclude)docs/plans"]
    out = subprocess.run(
        ["git", "log", "--no-walk", "--format=%H", "-S", token, *commits, *spec],
        capture_output=True,
        text=True,
        check=False,
    )
    return bool(out.stdout.strip())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("plan")
    parser.add_argument("--ref")
    args = parser.parse_args()
    text = Path(args.plan).read_text(encoding="utf-8")
    found, marked = claims(text), claims(text, marked=True)
    ref = args.ref or _default_ref()
    try:
        misses = missing(found, ref)
        absent = set(missing(marked, ref, code_only=True))
    except RuntimeError as exc:
        print(f"check-plan-identifiers: {exc}", file=sys.stderr)
        return 2
    found_key = KEY.match(Path(args.plan).name)
    key = found_key.group(1) if found_key else None
    present = [m for m in marked if m not in absent]
    commits = story_commits(ref, key) if present else []
    built = {t for t in {t for t, _ in present} if built_by_story(t, commits)}
    present = [m for m in present if m[0] not in built]
    for token, line in misses:
        print(f"missing: {token} (line {line})")
    for token, line in present:
        print(f"exists: {token} (line {line}): marked new, already on {ref}")
    more = f", {len(present)} marked new but present" if present else ""
    print(f"{len(found)} claims checked, {len(misses)} missing{more}")
    return 1 if misses or present else 0


if __name__ == "__main__":
    sys.exit(main())
