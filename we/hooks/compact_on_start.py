#!/usr/bin/env python3
"""SessionStart hook, matcher ``compact``: give a compacted session its live context back.

Fail open: an exception while rendering prints one stderr line and no context.

Only in a repo with a crew; a ``--agent`` session (``agent_type``) gets nothing. A crew
``crew.py`` refuses (``CrewError``) is never silence: the head, the line
``<labels.crew_unreadable>: <reason>`` (``render_process.crew_notice`` over ``crew.fallback``),
the companion block for a pin and the memory hint; no board line and no epic, both read crew
values that may be the broken ones. The
summary of a compaction keeps little of what the session was doing, so this prints, for this
session only, in this order:

1. ``Epic update first: …`` when ``epic_age_precompact.py`` flagged this ``session_id`` (the flag
   file under ``<board dir>/epic-age/`` is consumed);
2. its board line from the crew's ``board.file`` (board v7: ``sessions[]``, matched by
   ``session_id``, else the pin, else the tmux window name) with the open questions it asked
   (``owner_queue[]`` with ``session`` = its name);
3. per key of that board line (``keys``): the open board questions on the key, whoever asked
   them, and the answers of the last ``ANSWER_DAYS`` days (``<board>-answers.jsonl``, the key
   and the ask from ``owner_queue`` or ``<board>-questions.jsonl``): single decisions on a story
   are what a summary drops; before them, for a session with a board line, its own questions of
   the last ``WITHDRAWN_DAYS`` days that were withdrawn unanswered and not for another question, the
   newest ``WITHDRAWN_MAX``: they are off the queue, and the human still waits for them;
4. for a master (``crew.role_of_session`` = ``master``) its epic: plan path and status, the last
   ``LOG_ENTRIES`` Updates Log entries by date, the open PRs (``scripts/epic_state.py``);
5. for a pin: reload the identity (``/we:materialize``, when the crew's ``weside_account``) and the
   role skill (``crew.skill_path``), the latter only when this start does not print the role card and
   the addendum anyway (``role_on_start.py``) or the skill's folder holds more than its ``SKILL.md``;
6. the hint to read its own memory file with open commitments; for a master the plan of each
   epic and its board line come first.

Budget ``render_process.BUDGET``: the board fields and the key block's texts are cut first (halved
per round), then the key block's answers, oldest first, then the Updates Log entries, then the
withdrawn questions; the
instructions and the questions this session asked stay whole. Over budget anyway: a stderr
pointer, exit 1. ``gh`` and ``tmux`` are injected (``runner``) for the tests.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import crew as crewlib
import epic_state
import hook_compat
import render_process

FIELDS = ("name", "role", "state", "topic", "now", "keys", "pr", "note", "status", "work", "epic")
FIELD_CAP = 1_500
LOG_ENTRIES = 3
LOG_CAP = 600
ANSWER_DAYS = 7
WITHDRAWN_DAYS = 14
WITHDRAWN_MAX = 8
WITHDRAWN_CAP = 120
# answer kinds that settle or reopen a question; a Read or a rebuild request decides nothing
DECIDING = (
    "accept",
    "deny",
    "followup",
    "update",
    "withdraw",
    "pr_merged",
    "pr_closed",
    "stale_head",
)
FLAG_DIR = "epic-age"
MEMORY = (
    "Before your next step, read your own memory file with open commitments (the task list via "
    "TaskList, else the checklist in your memory directory) and pick up what is still open."
)

MASTER_MEMORY = (
    "Before your next step, read the plan of each epic you hold (outcome, finish line, open entries, "
    "newest Updates Log lines) and your board line, then your own memory file with open commitments "
    "(the task list via TaskList, else the checklist in your memory directory) and pick up what is "
    "still open. The file is a summary; where it says otherwise, the plan holds."
)

Runner = Callable[..., subprocess.CompletedProcess]


def board_path(crew: dict[str, Any], crew_path: Path | None = None, env: Any = None) -> Path:
    """The crew's board as `board.py` finds it (`crew.board_file`): `board.file`, else the state
    dir's `board.json`; a crew without `board.file` never reads a path named "None"."""
    return crewlib.board_file(crew_path, crew, env)


def tmux_window(env: Any, runner: Runner = subprocess.run) -> str:
    if not env.get("TMUX"):
        return ""
    try:
        done = runner(
            ["tmux", "display-message", "-p", "#W"], capture_output=True, text=True, timeout=2
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip()


def load_board(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def find_session(board: dict, session_id: str, pin: str, window: str) -> dict | None:
    sessions = [s for s in board.get("sessions") or [] if isinstance(s, dict)]
    for test in (
        lambda s: session_id and s.get("session_id") == session_id,
        lambda s: pin and pin in (s.get("companion"), s.get("name")),
        lambda s: window and s.get("name") == window,
    ):
        hit = next((s for s in sessions if test(s)), None)
        if hit:
            return hit
    return None


def fmt(value: object, cap: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= cap else text[: cap - 1] + "…"


def board_block(crew: dict, board: dict | None, line: dict | None, cap: int, path: Path) -> str:
    coordinator = crewlib.holder_name(crew, "coordinator") or "the coordinator"
    if board is None:
        return f"Board: {path} unreadable; your board line could not be restored."
    if not line:
        return (
            f"Board: no line for this session in {path}. If you are a master, set yours "
            f"(`board.py set`, or tell {coordinator})."
        )
    rows = [f"- {k}: {fmt(line[k], cap)}" for k in FIELDS if line.get(k) not in (None, "", [])]
    human = str(crew["human"]["name"])
    label = crew["labels"]["recommendation"]
    asked = [
        q
        for q in board.get("owner_queue") or []
        if isinstance(q, dict) and q.get("session") == line.get("name")
    ]
    out = [f"Your board line ({path}, before the compaction):", *rows]
    if not asked:
        out.append("Open questions you asked: none on the board.")
        return "\n".join(out)
    out.append(f"Open questions you asked (waiting for {human}):")
    for q in asked:
        rec = f" · {label}: {fmt(q['recommendation'], 300)}" if q.get("recommendation") else ""
        out.append(f"- {q.get('id', '?')} {q.get('key', '')} · {fmt(q.get('ask', ''), 400)}{rec}")
    return "\n".join(out)


def _jsonl(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    rows = []
    for raw in text.splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _log(path: Path, kind: str) -> Path:
    """A log beside the board, as `board.StateDir.log_path` names it."""
    return path.with_name(f"{path.stem}-{kind}.jsonl")


def _keys(line: dict | None) -> list[str]:
    keys = (line or {}).get("keys")
    if isinstance(keys, str):
        keys = [keys]
    return [k for k in keys or [] if isinstance(k, str) and k]


def key_data(board: dict | None, line: dict | None, path: Path, now: datetime) -> dict[str, Any]:
    """Per key of the board line: the open questions (not this session's own, which the board block
    prints) and the deciding answers of the last ``ANSWER_DAYS`` days, oldest first."""
    keys = _keys(line)
    if not board or not keys:
        return {"keys": keys, "open": [], "answers": []}
    queue = [q for q in board.get("owner_queue") or [] if isinstance(q, dict)]
    own = line.get("name") if line else None
    open_q = [q for q in queue if q.get("key") in keys and q.get("session") != own]
    asked: dict[str, dict] = {}
    for row in [*_jsonl(_log(path, "questions")), *queue]:
        qid = row.get("id")
        if isinstance(qid, str) and row.get("key") and qid not in asked:
            asked[qid] = row
    since = now - timedelta(days=ANSWER_DAYS)
    answers = []
    for row in _jsonl(_log(path, "answers")):
        q = asked.get(str(row.get("id")))
        ts = _ts(row.get("ts"))
        if q and q.get("key") in keys and row.get("answer") in DECIDING and ts and ts >= since:
            answers.append({**row, "key": q.get("key"), "ask": q.get("ask") or ""})
    return {"keys": keys, "open": open_q, "answers": answers}


def withdrawn(line: dict | None, path: Path, now: datetime) -> list[dict]:
    """The questions this session asked whose last log line, at most ``WITHDRAWN_DAYS`` old, is a
    withdrawal naming no question it gave way to (``for``, or an id in its reason, as in
    ``board.py`` ``_absorbing``), and that no deciding answer names; oldest first, with the
    withdrawal's ``reason``."""
    own = str((line or {}).get("name") or "").strip().lower()
    if not own:
        return []
    asked: dict[str, dict] = {}
    last: dict[str, dict] = {}
    for row in _jsonl(_log(path, "questions")):
        qid = row.get("id")
        if not isinstance(qid, str):
            continue
        if row.get("outcome") == "posted":
            asked[qid] = row
        last[qid] = row
    since = now - timedelta(days=WITHDRAWN_DAYS)
    gone = []
    for qid, row in last.items():
        ts = _ts(row.get("ts"))
        reason = str(row.get("reason") or "")
        if row.get("outcome") != "withdrawn" or ts is None or ts < since:
            continue
        if row.get("for") or re.search(r"(?<![A-Za-z0-9])Q[0-9]", reason):
            continue
        if str(asked.get(qid, {}).get("session") or "").strip().lower() == own:
            gone.append((ts, {**asked[qid], "reason": reason}))
    if not gone:
        return []
    answered = {
        row.get("id") for row in _jsonl(_log(path, "answers")) if row.get("answer") in DECIDING
    }
    gone.sort(key=lambda pair: pair[0])
    return [q for _, q in gone if q.get("id") not in answered]


def withdrawn_block(rows: list[dict]) -> str:
    if not rows:
        return ""
    return "\n".join(
        [
            "Withdrawn without an answer (bring back what is not settled):",
            *(
                f"- {q['id']} {q.get('key') or ''} · "
                f"{fmt(' '.join(str(q.get('ask') or '').split()), WITHDRAWN_CAP)}"
                + (
                    f" · reason: {fmt(' '.join(q['reason'].split()), WITHDRAWN_CAP)}"
                    if q["reason"]
                    else ""
                )
                for q in rows[-WITHDRAWN_MAX:]
            ),
        ]
    )


def _ts(text: object) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        ts = datetime.fromisoformat(re.sub(r"\.\d+", "", text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def key_block(data: dict[str, Any], cap: int, answers: int) -> str:
    if not data["keys"]:
        return ""
    keys = ", ".join(data["keys"])
    out = [f"Board questions on your keys ({keys}):"]
    if data["open"]:
        out.append("Open (asked by other sessions):")
        out += [
            f"- {q.get('id', '?')} {q.get('key', '')} ({q.get('session') or '?'}) · "
            f"{fmt(q.get('ask', ''), cap)}"
            for q in data["open"]
        ]
    else:
        out.append("Open (asked by other sessions): none.")
    shown = data["answers"][-answers:] if answers else []
    if not shown:
        out.append(f"Answers of the last {ANSWER_DAYS} days: none shown.")
        return "\n".join(out)
    out.append(
        f"Answers of the last {ANSWER_DAYS} days (they stand; read each before you decide):"
    )
    for a in shown:
        # further lines of a message are quoted, so none of them stands there as an entry of the list
        words = fmt(a.get("quote") or "", cap).replace("\n", "\n  > ")
        quote = f' · "{words}"' if words else ""
        # A yes on a merge question counts for one head; answer.py writes `pr` on each such line.
        head = f" · approved head {a['head']}" if a.get("head") else " · no approved head known"
        out.append(
            f"- {a.get('id')} {a['key']} {a.get('answer')} {str(a.get('ts', ''))[:16]}Z"
            f"{head if a.get('answer') == 'accept' and (a.get('head') or a.get('pr')) else ''}"
            f"{quote} · ask: {fmt(a['ask'], cap)}"
        )
    return "\n".join(out)


def card_printed(crew_path: Path, crew: dict, pin: str, env: Any, hook_input: dict) -> bool:
    """Whether ``role_on_start.py`` prints this pin's role card and addendum in the same start: the
    same parts and the same budget, without running the extra repos' hooks (their output is cut
    first and never costs the card)."""
    try:
        role = crewlib.role_of_session(crew, env, hook_input)
        found = crewlib.member(crew, pin)
        if role is None or role == "worker" or found is None:
            return False
        shown = render_process.fitted(crew, render_process.session_form(role))
        parts = render_process.card_parts(crew_path, shown, role, found[0], run_hooks=False)
        if parts.addendum is None:
            return False
        cwd = str(hook_input.get("cwd") or os.getcwd())
        start = render_process.start_notes(crew_path, crew, cwd, env)
        render_process.compose(parts._replace(notes=(*start, *parts.notes)))
    except (OSError, crewlib.CrewError, render_process.RenderError):
        return False
    return True


def companion_block(crew: dict, pin: str, cwd: str, card: bool = False) -> str:
    """``card``: the same start prints the role card and addendum, so the role skill is asked for only
    when a file of its own lies beside it (a method it says to read)."""
    lead = f"You are the companion {pin} (WESIDE_COMPANION={pin})."
    found = crewlib.skill_path(pin, cwd)
    card = card and not (found and any(p.name != "SKILL.md" for p in found[0].parent.iterdir()))
    if card and not crew.get("weside_account"):
        return f"{lead} Continue as {pin}."
    coordinator = crewlib.holder_name(crew, "coordinator") or "the coordinator"
    skill = crewlib.skill_name(pin, crew) or pin
    if found is None:
        reload = f"no role skill `{skill}` found; ask {coordinator}"
    elif found[1]:
        reload = f"then invoke the Skill tool with `{skill}` (your role skill)"
    else:
        reload = f"then read your role skill `{found[0]}` (not loaded in this repo)"
    if card:
        first = (
            "The compaction dropped your identity prompt. Before your next reply, invoke the "
            "Skill tool with `we:materialize` (cache first, cheap)."
        )
    elif crew.get("weside_account"):
        first = (
            "The compaction dropped your identity prompt. Before your next reply, invoke the "
            f"Skill tool with `we:materialize` (cache first, cheap), {reload}."
        )
    else:
        first = f"Before your next reply, {reload.removeprefix('then ')}."
    return f"{lead} {first} Then continue as {pin}."


def epic_data(crew_path: Path, line: dict | None, cwd: Path, runner: Runner) -> dict[str, Any]:
    """The master's epic: plan, frontmatter, Updates Log and open PRs, or ``error``."""
    roots = list(dict.fromkeys([git_root(cwd, runner) or cwd, crew_path.parent.parent.resolve()]))
    try:
        plan = epic_state.resolve(line or {}, roots)
    except epic_state.EpicError as exc:
        return {"error": str(exc), "log": []}
    text = plan.read_text(encoding="utf-8")
    meta = epic_state.frontmatter(text)
    key = str(meta.get("ticket") or "")
    keys = [key, *epic_state.story_keys(plan.parent.parent.parent, key)] if key else []
    return {
        "plan": plan,
        "meta": meta,
        "log": epic_state.updates_log(text),
        "prs": epic_state.open_prs(cwd, keys, runner),
    }


def epic_block(data: dict[str, Any], entries: int) -> str:
    if "error" in data:
        return data["error"]
    meta, log, prs = data["meta"], data["log"], data["prs"]
    out = [
        f"Your epic {meta.get('ticket') or ''}: {data['plan']} (status: "
        f"{meta.get('status') or 'unknown'})"
    ]
    if not log:
        out.append("Updates Log: none in the plan.")
    elif entries:
        out.append(f"Updates Log, last {min(entries, len(log))} by date:")
        out += [f"- {d} — {fmt(t, LOG_CAP)}" for d, t in log[-entries:]]
    if prs is None:
        out.append("Open PRs: unknown (gh failed).")
    elif not prs:
        out.append("Open PRs: none.")
    else:
        out.append("Open PRs:")
        for pr in prs:
            repo = (pr.get("repository") or {}).get("nameWithOwner") or ""
            out.append(f"- {repo}#{pr.get('number')} {pr.get('title', '')} {pr.get('url', '')}")
    return "\n".join(out)


def git_root(cwd: Path, runner: Runner) -> Path | None:
    try:
        done = runner(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    out = done.stdout.strip()
    return Path(out).resolve() if done.returncode == 0 and out else None


def take_flag(board: Path, session_id: str) -> bool:
    if not session_id or "/" in session_id:
        return False
    flag = board.parent / FLAG_DIR / session_id
    try:
        flag.unlink()
    except OSError:
        return False
    return True


def refused(crew: dict, hook_input: dict, env: Any, cwd: str) -> tuple[str | None, str | None]:
    """The compact block for a refused crew (``crew``: ``crew.fallback``)."""
    _, pin = crewlib.session_kind(env, None, hook_input)
    parts = ["Context restored after compaction:", render_process.crew_notice(crew) or ""]
    parts += [companion_block(crew, pin, cwd)] if pin else []
    master = crewlib.role_of_session(crew, env, hook_input) == "master"
    return "\n\n".join([*parts, MASTER_MEMORY if master else MEMORY]), None


def render(
    hook_input: dict, env: Any, runner: Runner = subprocess.run, now: datetime | None = None
) -> tuple[str | None, str | None]:
    """(additionalContext or None, stderr line or None)."""
    if hook_input.get("agent_type"):
        return None, None
    cwd = str(hook_input.get("cwd") or os.getcwd())
    try:
        crew_path, crew = crewlib.find_and_load(cwd)
    except crewlib.CrewError as exc:
        return refused(crewlib.fallback(crewlib.find(cwd), str(exc)), hook_input, env, cwd)
    if crew is None or crew_path is None:
        return None, None
    session_id = str(hook_input.get("session_id") or "")
    _, pin = crewlib.session_kind(env, None, hook_input)
    path = board_path(crew, crew_path, env)
    board = load_board(path)
    window = "" if board is None else tmux_window(env, runner)
    line = find_session(board, session_id, pin, window) if board else None
    flagged = take_flag(path, session_id)
    head = ["Context restored after compaction:"]
    if flagged:
        head.insert(
            0,
            "Epic update first: the epic's Updates Log is older than a day; run the "
            "epic update (`/we:epic` update) before your next story.",
        )
    card = bool(pin) and card_printed(crew_path, crew, pin, env, hook_input)
    tail = [companion_block(crew, pin, cwd, card)] if pin else []
    master = crewlib.role_of_session(crew, env, hook_input) == "master"
    tail.append(MASTER_MEMORY if master else MEMORY)
    data = epic_data(crew_path, line, Path(cwd), runner) if master else None
    now = now or datetime.now(timezone.utc)
    keyed = key_data(board, line, path, now)
    gone = withdrawn_block(withdrawn(line, path, now))
    entries, cap, answers = LOG_ENTRIES, FIELD_CAP, len(keyed["answers"])
    while True:
        epic = epic_block(data, entries) if data else ""
        keys = key_block(keyed, min(cap, 400), answers)
        parts = [
            *head,
            board_block(crew, board, line, cap, path),
            *([gone] if gone else []),
            *([keys] if keys else []),
            *([epic] if epic else []),
            *tail,
        ]
        text = "\n\n".join(parts)
        if len(text) <= render_process.BUDGET:
            return text, None
        if cap > 80:
            cap //= 2
        elif answers:
            answers -= 1
        elif entries:
            entries -= 1
        elif gone:
            gone = ""
        else:
            return (
                None,
                f"compact_on_start: {len(text)} chars > {render_process.BUDGET}; not loaded",
            )


def main() -> int:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except (ValueError, OSError):
        data = {}
    raw_input = data if isinstance(data, dict) else {}
    try:
        text, error = render(hook_compat.normalize_input(raw_input), os.environ)
    except Exception as exc:  # fail open: lost context is a comfort, never a reason to stall
        print(f"compact_on_start: skipped ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 0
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
