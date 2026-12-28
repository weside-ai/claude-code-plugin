#!/usr/bin/env python3
"""SessionStart hook: starts the crew's event poller and this session's event tail.

Only in a project whose ``.weside/config.json`` has an ``events:`` block, or whose crew file
(``crew.find``: its own or the one its ``crew`` pointer names) lies in a repo with that block: then
poller and tail are that repo's, so a session in a repo that only points at the crew still gets the
crew's lines without a second poller. Its own block wins. Elsewhere nothing, exit 0. A worker's
session (or a consultation) starts nothing either. Otherwise:

1. ``event_poller.ensure``: the project's one poller (``scripts/command_center/event_poller.py``,
   rooted in the main worktree), unless one runs; it starts with ``HOME``, ``PATH`` and ``LANG`` only, never a ``CLAUDE_*``
   variable, so it holds no inbox token;
2. ``event_tail.spawn``: this session's tail, only for a crew member's session (its pin) or a
   master without a companion (``WE_ROLE=master``: it receives its epic's lines), never a worker; the tail gets the session's inbox socket and token in its environment, never in argv or
   a file, and ``CLAUDE_CODE_SESSION_ID`` from the hook input (it reads the session's board line).
   A running tail keeps its process over ``/clear``; ``event_tail.hand_over`` gives it the new id.
   Not on ``startup``: a ``claude -p`` started inside a session may carry that session's socket.

Prints nothing on success: the lines arrive later through the inbox. Fails open: any failure is
one stderr line ``events_on_start: skipped (<class>: <message>)`` and exit 0.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "command_center"))


def start(hook_input: dict, environ: dict) -> list[str]:
    """What it started (``events: …`` lines); [] when neither the project nor its crew's repo
    has ``events:``."""
    import crew as crew_mod  # noqa: PLC0415  (import cost only where the hook acts)
    import event_poller  # noqa: PLC0415
    import event_tail  # noqa: PLC0415

    cwd = hook_input.get("cwd") or os.getcwd()
    root = event_poller.project_root(cwd)
    if root is not None and not _has_events(event_poller, root):
        crew_file = crew_mod.find(root)  # the crew pointer: its file's repo may hold the block
        root = event_poller.project_root(crew_file.parent) if crew_file else None
    if root is None or not _has_events(event_poller, root):
        return []
    kind, _ = crew_mod.session_kind(environ, hook_input.get("agent_type"), hook_input)
    if kind in ("worker", "consult"):
        return []  # a worker neither hosts the crew's poller nor receives lines
    said = [event_poller.ensure(root, environ)]
    env = dict(environ)
    if hook_input.get("session_id"):
        env["CLAUDE_CODE_SESSION_ID"] = str(hook_input["session_id"])
        if hook_input.get("source") not in (None, "startup"):
            event_tail.hand_over(root, env)
    said.append(event_tail.spawn(root, env))
    return said


def _has_events(event_poller, root: Path) -> bool:
    return event_poller.read_block(root / ".weside" / "config.json") is not None


def main() -> int:
    try:
        import hook_compat  # noqa: PLC0415

        raw = json.loads(sys.stdin.read() or "{}")
        hook_input = hook_compat.normalize_input(raw if isinstance(raw, dict) else {})
        start(hook_input, dict(os.environ))
    except Exception as exc:  # a session start never fails on the event wiring
        print(f"events_on_start: skipped ({type(exc).__name__}: {exc})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
