"""load_target.py: the target, what the machine measures against it, and the answer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import load_target as lt  # noqa: E402

GIB = 1024**3
NOW = 1_000_000.0
SAFE = {
    "memory_bytes": 16 * GIB,
    "cpu_share": 0.5,
    "memory_window_s": 1800,
    "cpu_window_s": 1800,
    "settle_s": 300,
}
POD = {"safe": SAFE, "cpu_limit_cores": 16.0}


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("WE_STATE_DIR", str(tmp_path / "state"))
    return tmp_path / "state"


def found(memory=8 * GIB, cores=2.0, seconds=600, step=60, safe=SAFE):
    """A stored measurement: `seconds` of samples up to NOW at a steady use."""
    kept = None
    for at in range(int(NOW) - seconds, int(NOW) + 1, step):
        pod = {"anon_bytes": memory, "cpu_usage_usec": int((at - 900_000) * cores * 1e6)}
        kept = lt.keep(kept, at, pod, lt.safe_of({**POD, "safe": safe}))
    return {"safe": lt.safe_of({**POD, "safe": safe}), "samples": kept}


def test_the_machine_where_nobody_set_a_target_reports_65():
    assert lt.answer(found(), NOW)["target"] == 65


@pytest.mark.parametrize(
    ("target", "measured", "state", "may_start"),
    [
        (0, 0, "off", False),
        (0, 40, "off", False),
        (0, None, "off", False),
        (65, None, None, None),
        (65, 71, "above", False),
        (65, 70, "reached", False),
        (65, 65, "reached", False),
        (65, 64, "below", True),
        (100, 99, "below", True),
        (100, 100, "reached", False),
        (100, 105, "reached", False),
        (100, 106, "above", False),
        # 100 % measured or more: nothing new, whatever the target says
        (98, 100, "reached", False),
    ],
)
def test_the_answer_at_every_border(target, measured, state, may_start):
    assert lt.compare(target, measured) == state
    assert lt.may_start(state) is may_start


@pytest.mark.parametrize("stored", [None, "x", {}, {"safe": None, "error": "exit 1"}, {"safe": 3}])
def test_a_target_set_to_0_is_off_without_any_measurement(stored):
    assert lt.answer(stored, NOW) is None  # nobody set one
    lt.set_target(5)
    assert lt.answer(stored, NOW) is None
    lt.set_target(0)
    got = lt.answer(stored, NOW)
    assert (got["target"], got["state"], got["may_start"], got["gap"]) == (
        0,
        "off",
        False,
        "not_measured",
    )
    # a command that ran and prints no safe limits takes no target, whatever is left in the file
    assert lt.answer({"printed": {}, "safe": None}, NOW) is None


def test_a_lower_target_answers_no_until_measured_is_below_it():
    lt.set_target(40)
    assert lt.answer(found(), NOW)["may_start"] is False  # 50 measured
    assert lt.answer(found(memory=6 * GIB, cores=1), NOW)["may_start"] is True  # 38


def test_measured_is_the_tightest_share_against_its_safe_limit():
    got = lt.answer(found(memory=8 * GIB, cores=6.0), NOW)
    assert (got["measured"], got["tightest"], got["state"]) == (75, "cpu", "above")
    assert got["safe"] == {
        "percent": 75,
        "tightest": "cpu",
        "window_minutes": 30,
        "memory": {"percent": 50, "used": 8 * GIB, "limit": 16 * GIB},
        "cpu": {"percent": 75, "used": 6.0, "limit": 8.0},
    }
    assert got["memory_now"] == {"percent": 50, "used": 8 * GIB, "limit": 16 * GIB}


def test_memory_is_the_mean_of_the_window_and_memory_now_the_last_sample():
    kept = found(memory=4 * GIB, seconds=3600)
    pod = {"anon_bytes": 12 * GIB, "cpu_usage_usec": int(100_060 * 2e6)}
    kept["samples"] = lt.keep(kept["samples"], NOW + 60, pod, kept["safe"])
    assert kept["samples"][-1]["at"] - kept["samples"][0]["at"] <= 1800
    got = lt.answer(kept, NOW + 60)
    assert got["safe"]["memory"]["percent"] == 27  # (30 x 4 + 12) / 31
    assert got["memory_now"]["percent"] == 75


def test_no_value_before_the_settling_time_has_passed():
    got = lt.answer(found(seconds=240), NOW)
    assert (got["measured"], got["safe"], got["gap"], got["state"]) == (
        None,
        None,
        "warming_up",
        None,
    )
    assert got["target"] == 65 and got["memory_now"]["percent"] == 50
    assert lt.answer(found(seconds=300), NOW)["measured"] == 50


def test_a_reading_older_than_the_settling_time_is_none():
    assert lt.answer(found(), NOW + 301)["gap"] == "stale"
    assert lt.answer(found(), NOW + 301)["measured"] is None


def test_a_counter_that_restarted_drops_the_samples_before_it():
    kept = found()
    pod = {"anon_bytes": GIB, "cpu_usage_usec": 5}
    kept["samples"] = lt.keep(kept["samples"], NOW + 60, pod, kept["safe"])
    assert len(kept["samples"]) == 1
    assert lt.answer(kept, NOW + 60)["gap"] == "warming_up"


@pytest.mark.parametrize(
    "safe",
    [
        None,
        {},
        {**SAFE, "cpu_share": 0},
        {**SAFE, "cpu_share": 1.5},
        {**SAFE, "memory_bytes": True},
        {**SAFE, "settle_s": "300"},
    ],
)
def test_a_command_without_safe_limits_means_no_target(safe):
    assert lt.safe_of({"safe": safe}) is None
    assert lt.answer({"safe": None, "samples": []}, NOW) is None


@pytest.mark.parametrize(
    "text",
    ["", "{", "[]", '{"percent": 101}', '{"percent": "40"}', '{"percent": true}', "{}"],
)
def test_a_damaged_target_file_counts_as_none(state, text):
    lt.set_target(10)
    lt.path().write_text(text)
    assert lt.target() == 65
    lt.set_target(30)
    assert lt.target() == 30


def test_the_target_is_one_private_file_of_the_machine(state):
    lt.set_target(0)
    assert lt.path() == state / "crew" / "target.json"
    assert lt.path().stat().st_mode & 0o777 == 0o600
    got = json.loads(lt.path().read_text())
    assert (got["percent"], got["by"]) == (0, "terminal")


@pytest.mark.parametrize("percent", [-1, 101, 6.5, True, "40", None])
def test_only_a_whole_number_from_0_to_100_is_a_target(percent):
    with pytest.raises(ValueError):
        lt.set_target(percent)
    assert lt.read() is None
