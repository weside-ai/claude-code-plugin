"""limits.py: the crew's limits command into the /board load line, and its one stored result."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import threading
import time
from datetime import timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import limits

FAKE_CSWAP = """#!{python}
import pathlib, sys
here = pathlib.Path(__file__).parent
with (here / "calls").open("a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\\n")
answer = here / (sys.argv[1] + ".json")
sys.exit("no such verb") if not answer.is_file() else print(answer.read_text())
"""


@pytest.fixture(autouse=True)
def own_machine(tmp_path, monkeypatch):
    """A state directory and a `cswap` of the test's own; returns the folder of the fake."""
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "cswap").write_text(FAKE_CSWAP.format(python=sys.executable))
    (tools / "cswap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("WE_STATE_DIR", str(tmp_path / "state"))
    return tools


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


# --- one measurement for every caller --------------------------------------------------------------


def _counting(tmp_path, printed=PRINTED, sleep=0.0) -> tuple:
    """(crew file, how often its command ran)."""
    script, runs = tmp_path / "measure.py", tmp_path / "runs"
    script.write_text(
        f"import time\nopen({str(runs)!r}, 'a').write('x')\ntime.sleep({sleep})\n"
        f"print({json.dumps(printed)!r})\n"
    )
    crew = _crew(tmp_path, f"{sys.executable} {script}")
    return crew, lambda: len(runs.read_text()) if runs.exists() else 0


def _clock(monkeypatch, at) -> list:
    now = [at]
    monkeypatch.setattr(limits, "clock", lambda: now[0])
    return now


def test_two_callers_at_once_measure_once_and_nobody_waits(tmp_path):
    crew, ran = _counting(tmp_path, sleep=1.5)
    first = threading.Thread(target=limits.measure, args=(crew,))
    first.start()
    while not ran():
        time.sleep(0.01)
    assert "error" in _run("--crew", str(crew))  # the first result ever: there is none to give
    assert first.is_alive()
    first.join()
    assert [_run("--crew", str(crew))["load"]["value"] for _ in range(2)] == [0.72, 0.72]
    assert ran() == 1


def test_a_caller_that_waited_for_nothing_takes_the_result_just_written(tmp_path, monkeypatch):
    """Two callers find an old result; the second gets the lock after the first has written."""
    crew, ran = _counting(tmp_path)
    real = limits._lock

    def late(folder):
        monkeypatch.setattr(limits, "_lock", real)
        limits.measure(crew)
        return real(folder)

    monkeypatch.setattr(limits, "_lock", late)
    assert "printed" in limits.measure(crew)
    assert ran() == 1


def test_a_stored_result_ages_and_is_measured_anew_after_a_minute(tmp_path, monkeypatch):
    now = _clock(monkeypatch, 1_000_000.0)
    crew, ran = _counting(tmp_path)
    limits.measure(crew)
    now[0] += 59
    assert limits.run(crew)["load"]["quota"]["age_s"] == 179 and ran() == 1
    now[0] += 2
    with (tmp_path / "state" / "crew" / limits.LOCK).open() as held:
        fcntl.flock(held, fcntl.LOCK_EX)  # another one measures: the last one with its age
        assert limits.run(crew)["load"]["pod"]["age_s"] == 66 and ran() == 1
        now[0] += limits.STALE_S
        assert limits.run(crew)["load"]["value"] is None  # and past an hour none at all
    assert limits.run(crew)["load"]["pod"]["age_s"] == 5 and ran() == 2


def test_the_stored_result_is_the_crews_own_and_private(tmp_path, monkeypatch):
    now = _clock(monkeypatch, 1_000_000.0)
    crew, ran = _counting(tmp_path)
    limits.measure(crew)
    path = tmp_path / "state" / "crew" / limits.RESULT
    assert path.stat().st_mode & 0o777 == 0o600
    (tmp_path / "second").mkdir()
    second = _crew(tmp_path / "second", None)
    second.write_text(crew.read_text())  # another crew, the same command, the same state folder
    assert limits.last(second) is None
    path.write_text("{")
    assert limits.last(crew) is None and "printed" in limits.measure(crew) and ran() == 2
    # a worktree has the crew file at a path of its own, and is the same crew
    for repo in (tmp_path, tmp_path / "second"):
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        url = "https://git.example.org/acme/app.git"
        subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", url], check=True)
    now[0] += 61
    limits.measure(crew)
    assert limits.last(second) is not None


@pytest.mark.parametrize("depth", [500, 5_000])
def test_nested_nonsense_is_stored_like_any_result(tmp_path, depth):
    """Which depth is too deep for the parser depends on the Python: a result there is either way."""
    script = tmp_path / "deep.py"
    script.write_text(f"print('{{\"quota\": ' + '[' * {depth} + ']' * {depth} + '}}')")
    crew = _crew(tmp_path, f"{sys.executable} {script}")
    limits.measure(crew)
    assert limits.last(crew) is not None


def test_without_a_state_folder_the_board_still_measures(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("WE_STATE_DIR", str(tmp_path / "file"))
    crew, _ran = _counting(tmp_path)
    assert limits.run(crew)["load"]["value"] == 0.72


def test_a_hanging_command_ends_with_all_it_started_and_its_failure_is_the_result(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(limits, "TIMEOUT_S", 0.5)
    begun, child = time.monotonic(), tmp_path / "child"
    crew = _crew(tmp_path, f"sh -c 'sleep 60 & echo $! > {child}; wait'")
    assert "ran past" in limits.measure(crew)["error"]
    assert "ran past" in limits.last(crew)["error"]
    ps = ["ps", "-o", "stat=", "-p", child.read_text().strip()]

    def runs() -> bool:
        state = subprocess.run(ps, capture_output=True, text=True, check=False).stdout.strip()
        return bool(state) and not state.startswith("Z")

    while runs():
        assert time.monotonic() - begun < 10
        time.sleep(0.05)


def test_cpu_is_the_mean_between_two_readings_and_never_a_zero_for_none(tmp_path, monkeypatch):
    now = _clock(monkeypatch, 1_000_000.0)

    def cpu(after, usage) -> tuple:
        now[0] += after
        pod = {**PRINTED["pod"], "cpu_limit_cores": 16.0}
        if usage is not None:
            pod["cpu_usage_usec"] = usage
        printed = "nonsense" if usage == "fails" else {**PRINTED, "pod": pod}
        found = limits.measure(_counting(tmp_path, printed)[0])
        got = (found.get("printed") or {}).get("pod") or {}
        return got.get("cpu_used_cores"), got.get("cpu_gap")

    assert cpu(0, 5_000_000) == (None, "first_reading")
    assert cpu(100, 255_000_000) == (2.5, None)
    assert cpu(100, 1_000_000) == (None, "counter_reset")
    assert cpu(100, 1_000_000) == (0.0, None)  # read twice and idle: this 0 is measured
    assert cpu(100, None) == (None, "not_read")
    assert cpu(100, "fails") == (None, None)
    assert cpu(100, 301_000_000) == (1.0, None)  # over the two that gave no counter
    assert cpu(601, 999_000_000) == (None, "first_reading")


ACCOUNTS = {
    "storeOnly": True,
    "accounts": [
        {
            "number": n,
            "email": f"user{n}@example.com",
            "alias": f"alias-{n}",
            "active": n == 3,
            "disabled": n == 4,
            "usageStatus": "ok",
            "usage": {
                "fiveHour": {"pct": 12.5},
                "sevenDay": {"pct": 55.0, "resetsAt": "2026-04-05T10:00:00Z"},
            },
            "storeFetchedAt": "2026-04-01T11:58:00Z",
            "storeAgeSeconds": 120,
            **({"threshold": 50.0} if n == 3 else {}),
        }
        for n in (3, 4)
    ],
}


@pytest.mark.parametrize(
    ("general", "weekly", "lines"),
    [
        (90.0, None, {3: [50.0, 50.0], 4: [90.0, 90.0]}),
        (90.0, 97.0, {3: [50.0, 97.0], 4: [90.0, 97.0]}),
        (None, None, {3: [50.0, None], 4: [None, None]}),  # the general ones were not read
    ],
)
def test_each_window_has_its_accounts_switch_point(tmp_path, own_machine, general, weekly, lines):
    (own_machine / "list.json").write_text(json.dumps(ACCOUNTS))
    if general is not None:
        pairs = {"autoswitch.threshold": general, "autoswitch.weeklyThreshold": weekly}
        doc = {"settings": [{"key": k, "value": v} for k, v in pairs.items()]}
        (own_machine / "config.json").write_text(json.dumps(doc))
    found = limits.measure(_counting(tmp_path)[0])
    got = {a["number"]: [w["line_percent"] for w in a["windows"]] for a in found["accounts"]}
    assert got == lines
    assert [w["hours"] for w in found["accounts"][0]["windows"]] == [5, 168]
    stored = (tmp_path / "state" / "crew" / limits.RESULT).read_text()
    assert "alias" not in stored and "@" not in stored
    # no call that could renew a token
    assert sorted((own_machine / "calls").read_text().splitlines()) == [
        "config list --json",
        "list --json --store-only",
    ]


def test_without_the_setting_no_account_is_read(tmp_path, own_machine):
    assert limits.measure(_crew(tmp_path, None)) == {"off": True}
    assert not (own_machine / "calls").exists() and not (tmp_path / "state").exists()


def test_a_crew_with_safe_limits_shows_its_target_and_one_without_does_not(tmp_path):
    safe = {
        "memory_bytes": 16,
        "cpu_share": 0.5,
        "memory_window_s": 1800,
        "cpu_window_s": 1800,
        "settle_s": 0,
    }
    printed = {**PRINTED, "pod": {**PRINTED["pod"], "safe": safe, "anon_bytes": 8}}
    crew, _ = _counting(tmp_path, printed)
    got = limits.run(crew)["load"]
    assert got["target"] == {"percent": 65, "measured": 50, "tightest": "memory", "state": "below"}
    (tmp_path / "other").mkdir()
    crew, _ = _counting(tmp_path / "other")
    assert "target" not in limits.run(crew)["load"]


def test_a_version_that_writes_load_json_ends_no_series(tmp_path, monkeypatch):
    """A session on an older plugin writes its result, which has no `samples`, beside ours."""
    now = _clock(monkeypatch, 1_000_000.0)
    safe = dict.fromkeys(("memory_window_s", "cpu_window_s"), 1800)
    safe.update(memory_bytes=16, cpu_share=0.5, settle_s=0)
    pod = {**PRINTED["pod"], "safe": safe, "anon_bytes": 8}
    crew, _ = _counting(tmp_path, {**PRINTED, "pod": pod})
    first = limits.measure(crew)
    assert first["samples"]
    old = {k: v for k, v in first.items() if k not in ("safe", "samples")}
    (tmp_path / "state" / "crew" / "load.json").write_text(json.dumps({**old, "at": now[0] + 60}))
    now[0] += 61
    assert limits.measure(crew)["samples"][: len(first["samples"])] == first["samples"]
    assert len(limits.last(crew)["samples"]) > len(first["samples"])


def test_board_load_prints_one_line_and_sets_the_target(tmp_path):
    board = Path(limits.__file__).resolve().parents[2] / "scripts" / "board.py"

    def load(*args):
        done = subprocess.run(
            [sys.executable, str(board), "load", *args],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            check=False,
        )
        return done.returncode, done.stdout.strip()

    code, out = load()
    assert code == 0 and json.loads(out)["target"] is None  # no crew, nothing measured
    safe = {
        "memory_bytes": 16,
        "cpu_share": 0.5,
        "memory_window_s": 1800,
        "cpu_window_s": 1800,
        "settle_s": 0,
    }
    _counting(tmp_path, {**PRINTED, "pod": {**PRINTED["pod"], "safe": safe, "anon_bytes": 8}})
    code, out = load("--set", "40")
    got = json.loads(out)
    assert code == 0 and "\n" not in out
    assert (got["target"], got["measured"], got["state"], got["may_start"]) == (
        40,
        50,
        "above",
        False,
    )
    assert got["memory_now"] == {"percent": 50, "used": 8, "limit": 16}
    assert load("--set", "101")[0] != 0 and json.loads(load()[1])["target"] == 40
