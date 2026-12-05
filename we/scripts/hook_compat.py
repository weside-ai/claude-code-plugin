"""Dual-runtime hook input/output adapter for Claude Code and Antigravity (agy).

Claude Code sends snake_case hook JSON (`tool_name`, `tool_input`, `session_id`, `source`,
`stop_hook_active`) and reads `hookSpecificOutput` / `systemMessage` / `decision: "block"`.
Antigravity (`agy`) sends camelCase protojson (`conversationId`, `hookEventName`, `toolCall`,
`continuationActive`, `transcriptPath`) and reads `injectSteps` / `decision: "allow"|"deny"|"ask"|"continue"`.

Normalizing at the boundary lets every `we` hook run identically in both CLIs without
duplicating hook logic.
"""

from __future__ import annotations

from typing import Any

_AGY_KEYS = frozenset(
    {"conversationId", "hookEventName", "toolCall", "continuationActive", "workspacePaths"}
)


def is_agy(payload: dict[str, Any]) -> bool:
    """True when ``payload`` follows Antigravity's camelCase hook schema."""
    return isinstance(payload, dict) and any(k in payload for k in _AGY_KEYS)


_TOOL_KEY_MAP: dict[str, tuple[str, str, str]] = {
    "run_command": ("Bash", "CommandLine", "command"),
    "read_file": ("Read", "Path", "file_path"),
    "edit_file": ("Edit", "Path", "file_path"),
    "write_file": ("Write", "Path", "file_path"),
}


def _map_tool_call(tc: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    raw_name = str(tc.get("name") or "")
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
    mapped = _TOOL_KEY_MAP.get(raw_name)
    if mapped:
        tool_name, src_key, dst_key = mapped
        return tool_name, {dst_key: str(args.get(src_key) or "")}
    if raw_name == "ask_question":
        return "AskUserQuestion", dict(args)
    return raw_name, dict(args)


def normalize_input(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a view of ``payload`` with Claude-Code keys populated from ``agy`` fields."""
    if not isinstance(payload, dict):
        return {}
    if not is_agy(payload):
        return payload

    out = dict(payload)
    for src, dst in (
        ("conversationId", "session_id"),
        ("hookEventName", "hook_event_name"),
        ("transcriptPath", "transcript_path"),
    ):
        if dst not in out and payload.get(src):
            out[dst] = str(payload[src])
    if "stop_hook_active" not in out and "continuationActive" in payload:
        out["stop_hook_active"] = bool(payload["continuationActive"])
    # Antigravity fires SessionStart only once at conversation startup (no `compact` or `resume`
    # source field), so defaulting to "startup" matches Claude Code's startup semantics.
    if "source" not in out and out.get("hook_event_name") == "SessionStart":
        out["source"] = "startup"

    tc = payload.get("toolCall")
    if isinstance(tc, dict) and "tool_name" not in out:
        out["tool_name"], out["tool_input"] = _map_tool_call(tc)

    return out


def format_session_start(
    payload: dict[str, Any],
    *,
    additional_context: str | None = None,
    system_message: str | None = None,
    session_title: str | None = None,
) -> dict[str, Any] | None:
    """Format a SessionStart hook output dict for Claude Code or agy."""
    if is_agy(payload):
        steps: list[dict[str, Any]] = []
        if additional_context:
            steps.append({"systemMessage": {"systemMessage": additional_context}})
        if system_message:
            steps.append(
                {
                    "systemMessage": {
                        "systemMessage": "",
                        "metadata": {"user_markdown": system_message},
                    }
                }
            )
        return {"injectSteps": steps} if steps else None

    out: dict[str, Any] = {}
    specific: dict[str, Any] = {"hookEventName": "SessionStart"}
    if session_title:
        specific["sessionTitle"] = session_title
    if additional_context is not None:
        specific["additionalContext"] = additional_context
    if len(specific) > 1:
        out["hookSpecificOutput"] = specific
    if system_message:
        out["systemMessage"] = system_message
    return out or None


def format_pre_tool_use(
    payload: dict[str, Any],
    *,
    decision: str | None = None,
    reason: str | None = None,
    additional_context: str | None = None,
) -> dict[str, Any] | None:
    """Format a PreToolUse hook output dict for Claude Code or agy."""
    if is_agy(payload):
        # Antigravity's PreToolUse schema requires `decision` and has no neutral hint-only field;
        # turning a hint into `"allow"` would bypass the user's permission prompt, so leave
        # decisionless hints silent and let normal permissions proceed.
        if decision is None:
            return None
        out: dict[str, Any] = {"decision": decision}
        msg = reason or additional_context
        if msg:
            out["reason"] = msg
        return out

    specific: dict[str, Any] = {"hookEventName": "PreToolUse"}
    if decision is not None:
        specific["permissionDecision"] = decision
    if reason is not None:
        specific["permissionDecisionReason"] = reason
    if additional_context is not None:
        specific["additionalContext"] = additional_context
    return {"hookSpecificOutput": specific} if len(specific) > 1 else None


def format_stop(payload: dict[str, Any], reason: str) -> dict[str, Any]:
    """Format a Stop-gate continuation/block output dict for Claude Code or agy."""
    if is_agy(payload):
        return {"decision": "continue", "reason": reason}
    return {"decision": "block", "reason": reason}


def format_prompt_context(payload: dict[str, Any], additional_context: str) -> dict[str, Any]:
    """Format a UserPromptSubmit / PreInvocation context injection for Claude Code or agy."""
    if is_agy(payload):
        return {"injectSteps": [{"systemMessage": {"systemMessage": additional_context}}]}
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": additional_context,
        }
    }
