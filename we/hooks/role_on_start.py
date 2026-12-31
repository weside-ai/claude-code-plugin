#!/usr/bin/env python3
"""SessionStart hook (every source: startup, resume, clear, compact): this session's role card (L1).

In a repo with a crew file it first enters the main checkout into the directory of main repos
(``crew_lookup.enter``), so the repos that crew lists find it.

Only in a repo with a crew (``scripts/crew.py find``); no crew → nothing, exit 0, but for one line
(``without_crew``): why the crew cannot be told, the step that moves an old ``crew`` pointer over, or,
for a worker or a crew's member alone, that the repo stands in no crew's ``repos``. A crew
``crew.py`` refuses (``CrewError``) is never silence: the role comes from ``crew.fallback`` (the
defaults: ``worker`` or ``master`` from the environment, a pin finds no member) and the line
``<labels.crew_unreadable>: <reason>`` (``render_process.crew_notice``) leads the notes. A session
without a role (``crew.role_of_session`` → None) gets nothing: the L0 from ``process_on_start.py``
is all it needs; after a refused crew it gets that line alone. Otherwise it prints, in this order, what
``scripts/render_process.py`` composes (``card_parts``, ``compose``):

1. the role card ``roles/<role>.md`` (a held role key, ``specialist``, ``master`` or ``worker``),
   with the names the L0 uses (``render_process.fitted``);
2. the repo addendum: a pinned member's ``<workplace>/.weside/roles/<slug>.md``, an unpinned
   master's or worker's ``<crew repo>/.weside/roles/<role>.md``, when present;
3. the notes: the start notes (``render_process.start_notes``, two crews: a state directory held by
   another crew, a plugin older than the user install pinned by a project-scope install; a
   session without a role gets them too), per extra repo of the member that does not exist here, ``extra repo <value> not
   found, skipped`` (``crew.extra_repos``; the card never depends on an extra repo);
4. per extra repo that exists: its ``AGENTS.md`` up to the first level-2 heading;
5. per extra repo: the output of each ``type: command`` SessionStart hook of its
   ``.claude/settings.json`` whose matcher takes this source, run there with this hook's input
   (timeout ``render_process.HOOK_TIMEOUT`` s each, ``render_process.EXTRA_HOOKS_CAP`` s for all
   together; a failure is the one line ``extra hook failed: <command>``, a hook past the cap
   ``extra hook skipped, total cap N s reached: <command>``). Each output is recorded for the
   role totals, which never run a hook.

The whole stays within ``render_process.BUDGET`` (Claude Code previews a longer hook output):
hook output is cut first, then head lines, each with a line naming the full source. Card,
addendum and notes over the budget → nothing printed, one stderr line naming the addendum, exit 1
(the budget gate keeps a repo from shipping that). Parts 1 to 4 do not read ``source``, so they
are byte-identical on every source; part 5 may differ by time and matcher. One exception: after a
compaction in a session whose plugin is older than the one installed for its cwd, the installed
version's own copy of this hook renders all of it (``plugin_install.handover``; a failing copy falls
back to this version, silently).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import crew as crewlib
import crew_lookup
import hook_compat
import plugin_install
import render_process

HANDOVER_TIMEOUT_S = 45  # of this hook's 60 s in hooks.json: its own render still fits after


def output(hook_input: dict, environ: dict | None = None) -> tuple[str | None, str | None]:
    """(additionalContext or None, stderr line or None)."""
    env = os.environ if environ is None else environ
    handed = plugin_install.handover("role_on_start.py", hook_input, env, HANDOVER_TIMEOUT_S)
    if handed:
        return handed[0], None  # the stale line comes once, from process_on_start.py
    cwd = hook_input.get("cwd") or os.getcwd()
    with contextlib.suppress(OSError, ImportError):  # the role does not wait for the directory
        crew_lookup.enter(cwd, repair=True)
    try:
        crew_path, crew = crewlib.find_and_load(cwd)
    except crewlib.CrewError as exc:
        crew_path = crewlib.find(cwd)
        crew = crewlib.fallback(crew_path, str(exc))
    if crew_path is None or crew is None:
        return without_crew(cwd, env), None
    notice = render_process.crew_notice(crew) if crew.get("crew_error") else None
    start = [] if crew.get("crew_error") else render_process.start_notes(crew_path, crew, cwd, env)
    role = crewlib.role_of_session(crew, env, hook_input)
    if role is None:
        lines = [n for n in (notice, *start) if n]
        return ("\n".join(lines) if lines else None), None
    kind, pin = crewlib.session_kind(env, hook_input.get("agent_type"), hook_input)
    found = crewlib.member(crew, pin) if pin and kind != "worker" else None
    slug = found[0] if found else ""
    try:
        shown = render_process.fitted(crew, render_process.session_form(role))
        parts = render_process.card_parts(crew_path, shown, role, slug, hook_input)
        lead = tuple(n for n in (notice, *start) if n)
        if lead:
            parts = parts._replace(notes=(*lead, *parts.notes))
        text, _ = render_process.compose(parts)
    except (OSError, crewlib.CrewError, render_process.RenderError) as exc:
        return None, f"role_on_start: {exc}; not loaded, read it with the Read tool"
    return text, None


def without_crew(cwd: str, env: dict) -> str | None:
    """The one line for a folder without a crew, None where nobody of a crew works in it."""
    answer = crew_lookup.lookup(cwd)
    if answer.kind == crew_lookup.UNKNOWN:
        return f"crew: cannot be told, so this session has no role: {answer.why}"
    try:
        slug = crew_lookup.origin(cwd)
        known, unread = crew_lookup.crews()
    except crew_lookup.LookupUnreadError:
        return None
    if _old_pointer(cwd):
        return (
            "crew: `.weside/config.json` names a crew file in `crew`, which is not read any more: put "
            f"`{'/'.join(slug.split('/')[-2:]) if slug else 'owner/repo'}` into `repos` of that crew's `.weside/crew.json`, start a "
            "session in its main repo once, then delete the key here"
        )
    if not (known or unread) or not (env.get("WE_STARTER") or _is_member(known, env)):
        return None
    main = f" ({known[0].file})" if len(known) == 1 else ""
    what = f"`{slug}` is in no crew's `repos`" if slug else "this folder is no repo with an origin"
    return (
        f"crew: {what}, so this session has no role and none of its work reaches the crew's circle; "
        f"a repo on the main repo's host joins by its `owner/repo` in `repos` of the main repo's `.weside/crew.json`{main}"
    )


def _old_pointer(cwd: str) -> bool:
    root = crew_lookup.repo_of(Path(cwd).resolve())[0] or Path(cwd)
    try:
        data = json.loads((root / ".weside" / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and isinstance(data.get("crew"), str)


def _is_member(known: list, env: dict) -> bool:
    pin = str(env.get("WESIDE_COMPANION") or "").strip()
    for found in known if pin else ():
        with contextlib.suppress(crewlib.CrewError), contextlib.redirect_stderr(io.StringIO()):
            if crewlib.member(crewlib.load(found.file, paths=False), pin):
                return True
    return False


def main() -> int:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except (ValueError, OSError):
        data = {}
    raw_input = data if isinstance(data, dict) else {}
    hook_input = hook_compat.normalize_input(raw_input)
    text, error = output(hook_input)
    if error:
        print(error, file=sys.stderr)
        return 1
    if text is not None:
        out = hook_compat.format_session_start(raw_input, additional_context=text)
        if out is not None:
            json.dump(out, sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
