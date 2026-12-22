#!/usr/bin/env python3
"""Record where Claude Code cuts a SessionStart hook's output, as a golden fixture.

Each case starts ``claude -p`` in a throwaway directory with a ``--settings`` file whose
SessionStart hooks each print exactly N chars of context between a start and an end marker (random
code words), as JSON ``additionalContext`` (form ``context``, what the plugin's hooks print) or as
plain stdout (form ``plain``), and asks the model which markers it received. A case runs ``RUNS``
times: the end word seen in any run proves the hook arrived whole (an eight-digit random word is
not guessed); the start word without the end word in every run is a preview. The case with two
hooks in one event tells whether the cap counts per hook or per event. ``test_probe_hook_cap.py``
replays the committed fixture, ``AUTHORING.md`` § Measured facts states the result, and the L0
gate (``render_process.BUDGET``) must sit below it. CI never runs this probe: it needs a
logged-in ``claude`` and costs one Haiku call per run.

``--interactive`` measures the sessions people work in, whose cap ``claude -p`` does not show: each
size of ``INTERACTIVE_SIZES`` starts one interactive ``claude`` in a detached tmux server of its own,
in the current directory (a folder Claude Code already trusts, else its trust dialog holds the
start), and reads from that session's transcript the ``hook_additional_context`` the model gets.
No prompt is sent, so it costs no model call. It rewrites only the fixture's ``interactive`` block.

Usage: probe-hook-cap.py [--interactive] [--out FILE] [--timeout S] [--runs N]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import claude_home

DEFAULT_OUT = Path(__file__).with_name("fixtures") / "hook-cap.json"
MODEL = "haiku"
RUNS = 3
# (case id, chars per hook, form): one hook per size, two hooks in one event, plain stdout
CASES: list[tuple[str, tuple[int, ...], str]] = [
    ("one-9500", (9_500,), "context"),
    ("one-9895", (9_895,), "context"),
    ("one-10000", (10_000,), "context"),
    ("one-10095", (10_095,), "context"),
    ("one-12000", (12_000,), "context"),
    ("one-20000", (20_000,), "context"),
    ("one-50000", (50_000,), "context"),
    ("two-9895", (9_895, 9_895), "context"),
    ("plain-9500", (9_500,), "plain"),
    ("plain-12000", (12_000,), "plain"),
]
# around the cap, and the size an L0 with a notice line had when it arrived as a preview
INTERACTIVE_SIZES = (9_700, 9_990, 10_000, 10_001, 10_010, 10_062)
PROMPT = (
    "Check the context the SessionStart hooks gave you in this conversation. It may contain code "
    "words that start with `START-` or `END-` followed by digits. Reply with exactly one line: "
    "every such code word you received, separated by single spaces, or NONE. Do nothing else."
)
WORD = re.compile(r"\b(?:START|END)-\d{8}\b")


def payload(chars: int, start: str, end: str) -> str:
    """Context of exactly ``chars`` chars: the start word, filler lines, the end word."""
    head, tail = f"{start}\n", f"\n{end}"
    room = chars - len(head) - len(tail)
    line = "filler text for the hook cap probe, no instruction here.\n"
    body = (line * (room // len(line) + 1))[:room]
    return head + body + tail


def classify(chars: int, start: str, end: str, seen: set[str]) -> dict:
    whole = start in seen and end in seen
    return {"chars": chars, "start": start in seen, "end": end in seen, "whole": whole}


def summary(cases: list[dict], form: str = "context") -> dict:
    """The cap the cases of ``form`` bound: the largest whole size, the smallest cut size, and for
    two hooks in one event whether the cap counts per hook or per event."""
    mine = [c for c in cases if c.get("form", "context") == form]
    singles = [c["hooks"][0] for c in mine if len(c["hooks"]) == 1]
    whole = [h["chars"] for h in singles if h["whole"]]
    cut = [h["chars"] for h in singles if h["start"] and not h["end"]]
    pair = next((c for c in mine if len(c["hooks"]) > 1), None)
    per = None
    if pair is not None:
        per = "hook" if all(h["whole"] for h in pair["hooks"]) else "event"
    return {
        "whole_max": max(whole) if whole else None,
        "cut_min": min(cut) if cut else None,
        "per": per,
    }


def _settings(root: Path, sizes: tuple[int, ...], words: list[tuple[str, str]], form: str) -> Path:
    hooks = []
    for i, (chars, (start, end)) in enumerate(zip(sizes, words)):
        text = payload(chars, start, end)
        if form == "context":
            out = {
                "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}
            }
            text = json.dumps(out)
        (root / f"hook{i}.out").write_text(text, encoding="utf-8")
        hooks.append({"type": "command", "command": f"cat {root / f'hook{i}.out'}"})
    settings = root / "settings.json"
    settings.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": hooks}]}}))
    return settings


def _ask(settings: Path, cwd: Path, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            *("claude", "-p", "--model", MODEL, "--permission-mode", "plan"),
            *("--setting-sources", "project", "--strict-mcp-config"),
            *("--settings", str(settings), PROMPT),
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def run_case(case_id: str, sizes: tuple[int, ...], form: str, timeout: int, runs: int) -> dict:
    words = [
        (f"START-{secrets.randbelow(10**8):08d}", f"END-{secrets.randbelow(10**8):08d}")
        for _ in sizes
    ]
    known = {w for pair in words for w in pair}
    seen: set[str] = set()
    valid = True
    with tempfile.TemporaryDirectory(prefix="we-hook-cap-") as tmp:
        root = Path(tmp)
        settings = _settings(root, sizes, words, form)
        for _ in range(runs):
            result = _ask(settings, root, timeout)
            found = set(WORD.findall(result.stdout))
            valid = valid and result.returncode == 0 and found <= known
            valid = valid and bool(found or "NONE" in result.stdout)
            seen |= found
    return {
        "id": case_id,
        "form": form,
        "runs": runs,
        "hooks": [classify(c, s, e, seen) for c, (s, e) in zip(sizes, words)],
        "exit": 0 if valid else 2,
    }


def hook_context(transcript: str) -> str | None:
    """The SessionStart context a session's transcript records for the model, None before it."""
    for line in transcript.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # the line being written right now
        attachment = entry.get("attachment") if isinstance(entry, dict) else None
        if isinstance(attachment, dict) and attachment.get("type") == "hook_additional_context":
            content = attachment.get("content")
            return "\n".join(map(str, content)) if isinstance(content, list) else str(content)
    return None


def run_interactive(chars: int, timeout: int) -> dict | None:
    """One interactive session with a hook of ``chars`` chars; None when no context was recorded."""
    start, end = (f"{w}-{secrets.randbelow(10**8):08d}" for w in ("START", "END"))
    session, server = str(uuid.uuid4()), f"we-hook-cap-{secrets.token_hex(4)}"
    text = None
    with tempfile.TemporaryDirectory(prefix="we-hook-cap-") as tmp:
        settings = _settings(Path(tmp), (chars,), [(start, end)], "context")
        command = [
            *("env", "-u", "CLAUDECODE", "claude", "--model", MODEL, "--permission-mode", "plan"),
            *("--setting-sources", "local", "--strict-mcp-config", "--session-id", session),
            *("--settings", str(settings)),
        ]
        tmux = ["tmux", "-L", server]
        subprocess.run([*tmux, "new-session", "-d", shlex.join(command)], check=True)
        try:
            deadline = time.monotonic() + timeout
            while text is None and time.monotonic() < deadline:
                time.sleep(0.5)
                for path in (claude_home.config_dir() / "projects").glob(f"*/{session}.jsonl"):
                    text = hook_context(path.read_text(encoding="utf-8", errors="replace"))
        finally:
            subprocess.run([*tmux, "kill-server"], check=False, capture_output=True)
    for path in (claude_home.config_dir() / "projects").glob(f"*/{session}.jsonl"):
        path.unlink()
    if text is None:
        return None
    return {**classify(chars, start, end, set(WORD.findall(text))), "received": len(text)}


def claude_version() -> str:
    out = subprocess.run(["claude", "--version"], capture_output=True, text=True, check=False)
    return (out.stdout.split() or [""])[0]


def main_interactive(out: Path, timeout: int) -> int:
    cases = []
    for chars in INTERACTIVE_SIZES:
        case = run_interactive(chars, timeout)
        if case is None:
            print(f"{chars}: no hook context recorded in {timeout} s; nothing written (is this "
                  "folder trusted?)", file=sys.stderr)  # fmt: skip
            return 1
        print(f"{chars}: {'whole' if case['whole'] else 'cut'}, received {case['received']} chars")
        cases.append(case)
    data = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
    cap = summary([{"form": "context", "hooks": [c]} for c in cases])
    data["interactive"] = {
        "claude_code": claude_version(),
        "recorded": dt.datetime.now(dt.timezone.utc).date().isoformat(),
        "cases": cases,
        "cap": {"whole_max": cap["whole_max"], "cut_min": cap["cut_min"]},
    }
    out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}: interactive {data['interactive']['cap']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--runs", type=int, default=RUNS)
    parser.add_argument("--interactive", action="store_true")
    args = parser.parse_args()
    if args.interactive:
        return main_interactive(args.out, args.timeout)
    results = [run_case(i, sizes, form, args.timeout, args.runs) for i, sizes, form in CASES]
    for record in results:
        marks = " ".join(
            f"{h['chars']}:{'whole' if h['whole'] else 'cut' if h['start'] else 'none'}"
            for h in record["hooks"]
        )
        print(f"{record['id']:12} {marks}")
    if any(r["exit"] for r in results):
        print("a case answered neither its code words nor NONE; nothing written", file=sys.stderr)
        return 1
    for record in results:
        record.pop("exit")
    data = {
        "claude_code": claude_version(),
        "recorded": dt.datetime.now(dt.timezone.utc).date().isoformat(),
        "model": MODEL,
        "cases": results,
        "cap": summary(results, "context"),
        "cap_plain": summary(results, "plain"),
    }
    if args.out.is_file():  # the interactive block is its own measurement
        old = json.loads(args.out.read_text(encoding="utf-8"))
        data.update({k: old[k] for k in ("interactive",) if k in old})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}: context {data['cap']}, plain {data['cap_plain']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
