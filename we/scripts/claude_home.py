#!/usr/bin/env python3
"""Where Claude Code keeps its own files, and the we plugin's options: one reader.

``config_dir()`` is Claude Code's config folder for this session: ``$CLAUDE_CONFIG_DIR`` (a pinned
session's profile, e.g. a claude-swap profile) else ``~/.claude``. Claude Code's own files live
there: ``settings.json``, ``.credentials.json`` (the MCP OAuth tokens), ``projects/`` (transcripts).

The plugin's shared state (``we-state``, ``we-timing``, ``we/news``, ``we/identity``, ``we-focus``)
stays under ``~/.claude`` on purpose: a pinned master and the unpinned sessions of the same crew
read one board, one news cursor, one identity cache. Those paths do not come from here.

``swap_profiles()`` lists the config folders claude-swap made for sessions with a profile of their own:
``claude agents`` lists a session under its own config folder only.

``plugin_option(key)`` reads a ``userConfig`` option of the we plugin: ``CLAUDE_PLUGIN_OPTION_<KEY>``
first (Claude Code sets it for the plugin's hooks), else ``pluginConfigs["we@weside-ai"].options``
in ``config_dir()/settings.json``. Either way a string ``false``/``0``/``no``/``off``/empty reads as
False, ``true``/``1``/``yes``/``on`` as True, other digits as an int; a JSON bool or number stays as
it is. A missing or unreadable settings file reads as no option.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

PLUGIN_ID = "we@weside-ai"
_FALSE = ("false", "0", "no", "off", "")


def config_dir(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    value = env.get("CLAUDE_CONFIG_DIR")
    if value:
        return Path(value).expanduser()
    home = env.get("HOME")
    return (Path(home) if home else Path.home()) / ".claude"


def swap_sessions(env: Mapping[str, str] | None = None) -> Path:
    """The folder claude-swap keeps its profiles in, one config folder each."""
    home = (os.environ if env is None else env).get("HOME")
    return (Path(home) if home else Path.home()) / ".local/share/claude-swap/sessions"


def swap_profiles(env: Mapping[str, str] | None = None) -> list[Path]:
    """Every profile's config folder, sorted; none without claude-swap."""
    try:
        return sorted(p for p in swap_sessions(env).iterdir() if p.is_dir())
    except OSError:
        return []


def settings(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    try:
        with open(config_dir(env) / "settings.json", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def plugin_options(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The we plugin's options from settings.json, from the ``we@weside-ai`` entry only: a fork
    installed from another marketplace never switches an option of this one."""
    configs = settings(env).get("pluginConfigs")
    entry = configs.get(PLUGIN_ID) if isinstance(configs, dict) else None
    opts = entry.get("options") if isinstance(entry, dict) else None
    return opts if isinstance(opts, dict) else {}


def _typed(raw: Any) -> Any:
    """A string option as the bool or int it spells; anything else unchanged."""
    if not isinstance(raw, str):
        return raw
    word = raw.strip().lower()
    if word in _FALSE:
        return False
    if word in ("true", "1", "yes", "on"):
        return True
    return int(word) if word.isdigit() else raw


def plugin_option(key: str, env: Mapping[str, str] | None = None) -> Any:
    env = os.environ if env is None else env
    raw = env.get("CLAUDE_PLUGIN_OPTION_" + key.upper())
    if raw is not None:
        return _typed(raw)
    return _typed(plugin_options(env).get(key))
