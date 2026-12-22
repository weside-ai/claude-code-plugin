#!/usr/bin/env python3
"""SessionStart hook: fast-forward the session's checkout to the default branch of origin.

Claude Code loads rules only at start and at compact, so a checkout behind `origin/<default>`
means the session works by stale rules. On every source (startup, resume, clear, compact) the
hook runs `git fetch` and `git merge --ff-only origin/<default>`, but only when HEAD is on the
default branch, no tracked file differs from it and no `index.lock` exists (another session is
committing). Untracked files and a moved submodule pointer do not hold the pull: a shared checkout
always has some, and git itself refuses a merge that would overwrite one. Otherwise it prints one
line, "Checkout N commits behind <default>, not pulled: <reason>", which names the files. A linked worktree on a feature
branch is left alone, silently. Never stash, reset, merge commit or submodule update.
Opt out with `"checkout_pull": false` in `.weside/config.json`.
Fail open: a network error gives up silently after `FETCH_TIMEOUT` seconds; any other error
prints one stderr line and nothing else.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import hook_compat

FETCH_TIMEOUT = 5
GIT_TIMEOUT = 5
NAMES_SHOWN = 5
ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}


def git(root: Path | str, *args: str, timeout: int = GIT_TIMEOUT) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-c", "submodule.recurse=false", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        env=ENV,
    )


def repo_root(cwd: str) -> Path | None:
    result = git(cwd, "rev-parse", "--show-toplevel")
    return Path(result.stdout.strip()) if result.returncode == 0 else None


def default_branch(root: Path) -> str | None:
    """`origin/HEAD` names it; without that, `main` or `master` if origin has it."""
    ref = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if ref.returncode == 0 and ref.stdout.strip().startswith("origin/"):
        return ref.stdout.strip()[len("origin/") :]
    for name in ("main", "master"):
        if git(root, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{name}").returncode == 0:
            return name
    return None


def is_linked_worktree(root: Path) -> bool:
    git_dir = git(root, "rev-parse", "--absolute-git-dir").stdout.strip()
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    return bool(git_dir and common and Path(git_dir) != Path(common))


def behind(root: Path, default: str) -> int:
    out = git(root, "rev-list", "--count", f"HEAD..refs/remotes/origin/{default}")
    return int(out.stdout.strip() or 0) if out.returncode == 0 else 0


LOCKED = "index.lock, another session is committing"


def locked(root: Path) -> bool:
    lock = git(root, "rev-parse", "--git-path", "index.lock").stdout.strip()
    return bool(lock) and (Path(root) / lock).exists()


def blocker(root: Path, default: str) -> str | None:
    """Why the checkout may not be pulled, or None when it may."""
    branch = git(root, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    if branch != default:
        return f"HEAD on {branch or 'a detached HEAD'}"
    if locked(root):
        return LOCKED
    changed = git(root, "diff", "HEAD", "--name-only", "-z", "--ignore-submodules=all")
    if changed.returncode != 0:
        return "git diff failed"
    names = [n for n in changed.stdout.split("\0") if n]
    return f"uncommitted changes in {listed(names)}" if names else None


def listed(names: list[str]) -> str:
    more = len(names) - NAMES_SHOWN
    return ", ".join(names[:NAMES_SHOWN]) + (f" and {more} more" if more > 0 else "")


def refusal(root: Path, default: str, stderr: str) -> str:
    """Why git refused the fast-forward: another session's lock, local commits, or the local
    files it would overwrite (git lists them on tab-indented lines)."""
    if locked(root):
        return LOCKED
    ref = f"refs/remotes/origin/{default}"
    if git(root, "merge-base", "--is-ancestor", "HEAD", ref).returncode != 0:
        return "not a fast-forward"
    names = [line.strip() for line in stderr.splitlines() if line.startswith("\t")]
    return f"git keeps local files: {listed(names)}" if names else "git refused the merge"


def fetch(root: Path) -> bool:
    try:
        done = git(root, "fetch", "-q", "--no-recurse-submodules", "origin", timeout=FETCH_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False
    return done.returncode == 0


def disabled(root: Path) -> bool:
    try:
        config = json.loads((root / ".weside" / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(config, dict) and config.get("checkout_pull") is False


def run(root: Path) -> str | None:
    """Pull when allowed; return the one line to show when not."""
    default = default_branch(root)
    current = git(root, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    if disabled(root) or default is None or (current != default and is_linked_worktree(root)):
        return None
    count = behind(root, default) if fetch(root) else 0
    if count == 0:
        return None
    reason = blocker(root, default)
    if reason is None:
        merged = git(root, "merge", "--ff-only", "-q", f"refs/remotes/origin/{default}")
        if merged.returncode != 0:
            reason = refusal(root, default, merged.stderr)
    if reason is None:
        return None
    return f"Checkout {count} commits behind {default}, not pulled: {reason}"


def main() -> int:
    try:
        raw_payload = json.load(sys.stdin)
    except ValueError:
        return 0
    try:
        if not isinstance(raw_payload, dict):
            return 0
        payload = hook_compat.normalize_input(raw_payload)
        root = repo_root(payload.get("cwd") or ".")
        text = run(root) if root else None
    except Exception as exc:
        print(f"checkout_pull_on_start: skipped ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 0
    if text:
        out = hook_compat.format_session_start(
            raw_payload,
            additional_context=f"we: {text}",
            system_message=f"we: {text}",
        )
        if out is not None:
            print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
