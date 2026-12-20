"""limits.py: the crew's limits command into the /board load line."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import limits

PRINTED = {
    "quota": {"ratio": 0.72, "window": "7d", "age_s": 120},
    "pod": {"ratio": 0.58, "sessions": 14, "max_sessions": 19, "age_s": 5},
    "resets": [
        {"name": "account 14", "at": "2026-12-26T21:00:00Z"},
        {"name": "account 4", "at": "2026-12-22T05:00:00+00:00"},
        {"name": "account 2", "at": "2026-12-27T05:00:00Z"},
    ],
}


def test_load_is_the_larger_ratio_and_the_resets_soonest_first_in_the_crew_zone():
    out = limits.load(PRINTED, ZoneInfo("Europe/Berlin"))
    assert out["value"] == 0.72
    assert out["quota"] == {"ratio": 0.72, "window": "7d", "age_s": 120}
    assert out["pod"] == {"ratio": 0.58, "sessions": 14, "max_sessions": 19, "age_s": 5}
    assert [(r["name"], r["label"]) for r in out["resets"]] == [
        ("account 4", "Tue 06:00"),
        ("account 14", "Sat 22:00"),
    ]


def test_a_stale_or_missing_part_has_no_ratio_and_no_load():
    stale = limits.load({**PRINTED, "quota": {"ratio": 0.4, "age_s": 7_200}}, timezone.utc)
    assert (
        stale["quota"] == {"ratio": None, "age_s": 7_200, "why": "reading stale"}
        and stale["value"] is None
    )
    missing = limits.load(
        {"quota": {"ratio": None, "why": "burn measured for less than 30 minutes"}}, timezone.utc
    )
    assert missing["quota"]["why"] == "burn measured for less than 30 minutes"
    assert missing["pod"] == {"ratio": None, "why": "no reading"} and missing["value"] is None


def _crew(tmp_path, command):
    (tmp_path / ".weside").mkdir(exist_ok=True)
    crew = tmp_path / ".weside" / "crew.json"
    board = {"board": {"limits_command": command}} if command is not None else {}
    crew.write_text(json.dumps({"version": 2, "roles": {}, "members": {}, **board}))
    return crew


def _run(*args):
    done = subprocess.run(
        [sys.executable, str(Path(limits.__file__)), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)


def test_without_a_crew_or_the_setting_the_header_stays_off(tmp_path):
    assert _run("--crew", str(_crew(tmp_path, None))) == {"off": True}
    assert _run() == {"off": True}


def test_a_failing_command_is_an_error_line(tmp_path):
    crew = _crew(tmp_path, f"{sys.executable} -c \"import sys; sys.exit('cswap missing')\"")
    assert _run("--crew", str(crew)) == {"error": "limits command exit 1: cswap missing"}
    _crew(tmp_path, "echo not-json")
    assert _run("--crew", str(crew)) == {"error": "limits command printed no JSON"}


def test_a_command_relative_to_the_crew_repo(tmp_path):
    script = tmp_path / "scripts" / "limits.sh"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\necho '" + json.dumps(PRINTED) + "'\n")
    script.chmod(0o755)
    out = _run("--crew", str(_crew(tmp_path, "scripts/limits.sh")))
    assert out["load"]["value"] == 0.72 and out["load"]["pod"]["max_sessions"] == 19
