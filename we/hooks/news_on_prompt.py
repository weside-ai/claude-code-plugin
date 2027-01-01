#!/usr/bin/env python3
"""UserPromptSubmit hook: the wake's counter — a pending note once, and a stale poller named — and
two quiet lines about the companion's weside side, and how a turn that a peer woke ends.

Five lines it may add as context, nothing else, and no network call:

- A pending note the wake poller wrote for this session's inbox socket
  (``<news dir>/pending-<socket basename>.json``) after a delivery the socket did not take: the
  hook claims it atomically (rename), prints the wake line once, deletes it, and adds 1 to the
  companion's ``hook_delivered`` counter for the UTC day. The line is rendered again from handoff
  ids and room refs, so a note carries no note text into the session.
- For a session bound to its pin whose socket had a poller (its lock file
  ``<news dir>/poller-<socket basename>.lock`` exists; only a started poller creates it):
  when the companion's ``last_ok`` (or, before the first success,
  the poller's ``started``) is older than three poll intervals (180 s),
  ``weside: wake stale since N min (last error: <class>)``.
- For the same session, at most once an hour: how many messages others wrote in the companion's DM
  since it was last told or started, and when the newest came; no sender and no content. The
  poller keeps the count in the companion's cursor file; naming it moves the mark.
- For a session bound to a member of a crew: its state text has gone stale, once
  (``scripts/member_state.py``, which counts the inputs here).
- For a companion's or a master's session in a crew, when the prompt is nothing but another
  session's message (``<cross-session-message``): end the turn with one short line. The process text
  says it too; here it stands where the turn begins. Never for a worker, whose turn ends with its
  report, and never for a plugin's relay (``from-plugin``: an event line, the human's answer).

The last three stand each in a guard of their own (``_guarded``): what fails there costs neither the
lines before nor the prompt.

What it cannot see: a line the socket accepted and never injected (held), and a wake the session
received but did not read. The docs call it the counter "hook delivered n times" until a forced
delivery failure against a real session proved it a fallback. Contract:
``references/companion-session.md`` § Wake; file formats: ``scripts/wake_poller.py``.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import hook_compat
import wake_poller
from identity_cache import read_binding

STALE_AFTER_S = 3 * wake_poller.INTERVAL_S


# A prompt never waits long on the cursor lock: past it the hook adds nothing (wake_poller.LockTimeout).
HOOK_LOCK_WAIT_S = 2.0
PEER = re.compile(r"<cross-session-message\b([^>]*)>.*?</cross-session-message>", re.S)
DM_LOCK_WAIT_S = 0.2  # the count can wait for the next prompt


def claim_pending(socket_path: str) -> dict | None:
    """Take this socket's pending note (rename first, so two prompts cannot both print it)."""
    note = wake_poller.pending_path(socket_path)
    claimed = note.with_name(f".{note.name}.{os.getpid()}.claimed")
    try:
        os.replace(note, claimed)
    except OSError:
        return None
    try:
        data = json.loads(claimed.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    finally:
        with contextlib.suppress(OSError):
            claimed.unlink()
    return data if isinstance(data, dict) else None


def pending_line(socket_path: str, now: float) -> str | None:
    data = claim_pending(socket_path)
    if data is None:
        return None
    companion = data.get("companion")
    handoffs = data.get("handoffs")
    if not isinstance(companion, str):
        return None
    try:
        if isinstance(handoffs, list):
            line = wake_poller.render_handoffs(
                companion, [{"id": h["id"], "from": h["from"]} for h in handoffs]
            )
        else:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    try:  # the count is bookkeeping: a busy lock skips it, the claimed line is still shown
        with wake_poller.locked_state(companion, wait_s=HOOK_LOCK_WAIT_S) as state:
            wake_poller.bump(state, "hook_delivered", now)
    except wake_poller.LockTimeout:
        pass
    return line


def pinned_companion(hook_input: dict, environ: dict) -> str | None:
    """The companion of a session bound to its pin, the only kind a poller serves."""
    pin = environ.get("WESIDE_COMPANION", "").strip()
    bound = read_binding(hook_input.get("session_id", "")) if pin else None
    return bound if bound and bound.lower() == pin.lower() else None


def stale_line(hook_input: dict, environ: dict, now: float) -> str | None:
    sock = environ.get("CLAUDE_CODE_MESSAGING_SOCKET", "")
    if not sock or not wake_poller.poller_lock_path(sock).exists():
        return None
    bound = pinned_companion(hook_input, environ)
    if bound is None:
        return None
    if not wake_poller.state_path(bound).exists():
        return None
    state = wake_poller.read_state(bound)
    ref = wake_poller.parse_iso(state["last_ok"]) or wake_poller.parse_iso(state["started"])
    if ref is None or now - ref <= STALE_AFTER_S:
        return None
    err = state["last_error"]
    minutes = int((now - ref) // 60)
    return (
        f"weside: wake stale since {minutes} min (last error: {err['class'] if err else 'none'})"
    )


def dm_line(hook_input: dict, environ: dict, now: float) -> str | None:
    bound = pinned_companion(hook_input, environ)
    if bound is None or wake_poller.take_dm(wake_poller.read_state(bound), now) is None:
        return None
    with wake_poller.locked_state(bound, wait_s=DM_LOCK_WAIT_S) as state:
        dm = wake_poller.take_dm(state, now)
    if dm is None:
        return None
    import crew  # noqa: PLC0415  (inside the guard)
    import member_state  # noqa: PLC0415

    with contextlib.redirect_stderr(io.StringIO()):
        zone = crew.time_zone(hook_input.get("cwd"), environ)
    newest = datetime.fromtimestamp(wake_poller.parse_iso(dm["newest"]), timezone.utc)
    at = member_state.clock(newest, datetime.fromtimestamp(now, timezone.utc), zone)
    count = f"{'more than ' if dm['at_cap'] else ''}{dm['count']}"
    noun = "message" if count == "1" else "messages"
    return f"weside: {count} new {noun} in your DM, newest {at}"


def state_line(hook_input: dict, environ: dict, now: float) -> str | None:
    session = hook_input.get("session_id", "")
    if read_binding(session) is None:
        return None  # most sessions: nothing more is loaded for them
    import member_state  # noqa: PLC0415  (inside the guard)

    cwd = hook_input.get("cwd") or os.getcwd()
    return member_state.on_prompt(cwd, session, datetime.fromtimestamp(now, timezone.utc), environ)


def peer_line(hook_input: dict, environ: dict, _now: float) -> str | None:
    found = list(PEER.finditer(str(hook_input.get("prompt") or "")))
    if not found or PEER.sub("", hook_input["prompt"]).strip():
        return None  # the human wrote in this prompt too
    if any("from-plugin=" in m.group(1) for m in found):
        return None
    import crew  # noqa: PLC0415  (only a peer's prompt pays the import)
    import render_process  # noqa: PLC0415

    kind, _pin = crew.session_kind(environ, hook_input.get("agent_type"), hook_input)
    master = kind == "unnamed" and str(environ.get("WE_ROLE", "")).strip() == "master"
    if kind != "named" and not master:
        return None
    with contextlib.redirect_stderr(io.StringIO()):
        _path, data = crew.find_and_load(hook_input.get("cwd") or os.getcwd())
    if data is None:
        return None
    human = render_process.render("{human.local}", data).strip()
    return (
        f"A peer woke this turn: end with one short line to {human}; more only if they must act, "
        "a date they know moves, or something they wait for is finished."
    )


def _guarded(line, *args) -> str | None:
    try:
        return line(*args)
    except Exception:
        return None


def output(hook_input: dict, environ: dict | None = None, now: float | None = None) -> dict | None:
    env = os.environ if environ is None else environ
    now = time.time() if now is None else now
    lines = []
    sock = env.get("CLAUDE_CODE_MESSAGING_SOCKET", "")
    if sock:
        line = pending_line(sock, now)
        if line:
            lines.append(line)
    stale = stale_line(hook_input, env, now)
    if stale:
        lines.append(stale)
    lines += filter(
        None, (_guarded(f, hook_input, env, now) for f in (dm_line, state_line, peer_line))
    )
    if not lines:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": "\n".join(lines),
        }
    }


def read_input() -> dict:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


if __name__ == "__main__":
    try:
        raw_input = read_input()
        answer = output(hook_compat.normalize_input(raw_input))
    except Exception:
        answer = None
        raw_input = {}
    if answer is not None:
        if hook_compat.is_agy(raw_input):
            ctx = (answer.get("hookSpecificOutput") or {}).get("additionalContext")
            if ctx:
                print(json.dumps(hook_compat.format_prompt_context(raw_input, ctx)))
        else:
            print(json.dumps(answer))
