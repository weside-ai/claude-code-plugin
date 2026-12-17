"""Tests for we/scripts/hook_compat.py and end-to-end agy hook compatibility."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent
sys.path.insert(0, str(HOOKS.parent / "scripts"))

import hook_compat  # noqa: E402


def test_normalize_agy_tool_call_and_session_fields():
    raw = {
        "conversationId": "conv-123",
        "hookEventName": "PreToolUse",
        "transcriptPath": "/tmp/t.jsonl",
        "continuationActive": True,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}},
    }
    norm = hook_compat.normalize_input(raw)
    assert norm["session_id"] == "conv-123"
    assert norm["hook_event_name"] == "PreToolUse"
    assert norm["transcript_path"] == "/tmp/t.jsonl"
    assert norm["stop_hook_active"] is True
    assert norm["tool_name"] == "Bash"
    assert norm["tool_input"] == {"command": "git status"}


def test_normalize_agy_session_start_sets_startup_source():
    norm = hook_compat.normalize_input({"conversationId": "c1", "hookEventName": "SessionStart"})
    assert norm["source"] == "startup"


def test_format_outputs_for_agy_vs_claude():
    agy = {"conversationId": "c1", "hookEventName": "SessionStart"}
    cc = {"session_id": "c1", "hook_event_name": "SessionStart"}

    assert hook_compat.format_session_start(agy, additional_context="L0") == {
        "injectSteps": [{"systemMessage": {"systemMessage": "L0"}}]
    }
    assert hook_compat.format_session_start(agy, system_message="Notice") == {
        "injectSteps": [
            {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "Notice"}}}
        ]
    }
    assert hook_compat.format_session_start(cc, additional_context="L0") == {
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "L0"}
    }

    assert hook_compat.format_pre_tool_use(
        {"toolCall": {"name": "run_command"}}, decision="deny", reason="blocked"
    ) == {"decision": "deny", "reason": "blocked"}
    assert hook_compat.format_pre_tool_use(
        {"tool_name": "Bash"}, decision="deny", reason="blocked"
    ) == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "blocked",
        }
    }

    assert hook_compat.format_stop({"conversationId": "c1"}, "keep going") == {
        "decision": "continue",
        "reason": "keep going",
    }
    assert hook_compat.format_stop({"session_id": "c1"}, "keep going") == {
        "decision": "block",
        "reason": "keep going",
    }


def test_verification_gate_hint_does_not_auto_approve_under_agy(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".weside").mkdir()
    (tmp_path / ".weside" / "config.json").write_text(
        json.dumps({"verification": {"required": True}}), encoding="utf-8"
    )
    payload = {
        "conversationId": "c1",
        "hookEventName": "PreToolUse",
        "cwd": str(tmp_path),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "gh pr create --fill"}},
    }
    res = subprocess.run(
        [sys.executable, str(HOOKS / "verification_gate.py")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    assert res.stdout.strip() == ""


def test_worker_rights_gate_denies_under_agy(tmp_path):
    payload = {
        "conversationId": "c1",
        "hookEventName": "PreToolUse",
        "cwd": str(tmp_path),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "git push origin main"}},
    }
    import os  # noqa: PLC0415

    res = subprocess.run(
        [sys.executable, str(HOOKS / "worker_rights_gate.py")],
        input=json.dumps(payload),
        env={**os.environ, "WE_ROLE": "worker", "WE_STATE_DIR": str(tmp_path / "state")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    out = json.loads(res.stdout)
    assert out["decision"] == "deny"
    assert "never for a worker" in out["reason"]


def test_optimization_reminder_accepts_agy_session_start(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    opt = tmp_path / ".weside" / "optimization" / "inbox"
    opt.mkdir(parents=True)
    (opt / "2026-12-01-test.md").write_text("---\nconfidence: high\n---\nbody\n", encoding="utf-8")

    payload = {"conversationId": "c1", "hookEventName": "SessionStart", "cwd": str(tmp_path)}
    res = subprocess.run(
        [sys.executable, str(HOOKS / "optimization_reminder.py")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    out = json.loads(res.stdout)
    step = out["injectSteps"][0]["systemMessage"]
    assert "open instruction finding" in step["metadata"]["user_markdown"]
