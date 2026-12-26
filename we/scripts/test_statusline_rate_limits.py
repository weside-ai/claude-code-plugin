"""statusline.js rate-limit recording and the cswap feed (WE_CSWAP_FEED_ACCOUNTS), against a stub `cswap`.

The format test runs the real `cswap import-usage` in a throwaway HOME when cswap is installed.
"""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from node_test_procs import real_node, reap

SCRIPT = Path(__file__).parent / "statusline.js"
EMAIL = "setup-token-1@example.test"
OTHER = "setup-token-2@example.test"

NODE = real_node()

pytestmark = pytest.mark.skipif(NODE is None, reason="statusline.js needs node")


@pytest.fixture(autouse=True)
def _no_process_outlives_its_test(tmp_path):
    """Every process a test started (detached refreshes too) ends with it: 0 left, else red."""
    yield
    left = reap(tmp_path)
    assert left == 0, f"{left} processes with HOME under {tmp_path} outlived the test"


def env_for(home, accounts=EMAIL, stub_dir=None):
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "XDG_DATA_HOME")}
    env["HOME"] = str(home)
    env["WE_CSWAP_FEED_ACCOUNTS"] = accounts
    if stub_dir:
        env["PATH"] = f"{stub_dir}{os.pathsep}{os.environ['PATH']}"
    return env


def stub_cswap(tmp_path):
    """A `cswap` that logs its argv and stdin, so no test reaches the real store."""
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    stub = stub_dir / "cswap"
    log = tmp_path / "cswap.log"
    stub.write_text(f'#!/bin/sh\necho "$@" > {log}.args\ncat > {log}\n')
    stub.chmod(0o755)
    return stub_dir, log


def write_rl(path, five=None, seven=None, email=EMAIL, age=0.0):
    entry = {"email": email, "organizationUuid": "", "observedAt": time.time() - age}
    entry["fiveHour"] = five
    entry["sevenDay"] = seven
    path.write_text(json.dumps({"schemaVersion": 1, "accounts": {"k": entry}}))


def reading_key(rate_limits):
    windows = (rate_limits.get("five_hour"), rate_limits.get("seven_day"))
    key = [w and [w["used_percentage"], w["resets_at"]] for w in windows]
    return json.dumps(key, separators=(",", ":"))


def bind_session(home, session_id, email, rate_limits=None, seen_at=None):
    """The binding a session's renders leave: the account it started under, its last reading."""
    folder = home / ".claude" / "we-rl-sessions"
    folder.mkdir(parents=True, exist_ok=True)
    binding = {"email": email, "organizationUuid": "", "reading": "", "since": 0, "seenAt": 0}
    if rate_limits:
        at = seen_at or time.time()
        binding |= {"reading": reading_key(rate_limits), "since": at, "seenAt": at}
    (folder / f"{session_id}.json").write_text(json.dumps(binding))


def record(home, session_id, rate_limits, stub_dir=None):
    """The detached child a render starts."""
    config = str(home / ".claude.json")
    subprocess.run(
        [NODE, str(SCRIPT), "--record-rate-limits", config, json.dumps(rate_limits), session_id],
        env=env_for(home, accounts=f"{EMAIL},{OTHER}", stub_dir=stub_dir),
        timeout=20,
        check=True,
    )


def switched_at(home, epoch_s):
    """cswap's store, last changed (a switch) at `epoch_s`."""
    linux, other = home / ".local" / "share" / "claude-swap", home / ".claude-swap-backup"
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch_s))
    for store in (linux, other):
        store.mkdir(parents=True, exist_ok=True)
        (store / "sequence.json").write_text(json.dumps({"lastUpdated": stamp}))


def set_active(home, email):
    (home / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"emailAddress": email, "organizationUuid": None}})
    )


def render(home, session_id, rate_limits, stub_dir=None, api_ms=0):
    subprocess.run(
        [NODE, str(SCRIPT)],
        input=json.dumps(
            {
                "session_id": session_id,
                "rate_limits": rate_limits,
                "cost": {"total_api_duration_ms": api_ms},
            }
        ),
        env=env_for(home, accounts=f"{EMAIL},{OTHER}", stub_dir=stub_dir),
        text=True,
        timeout=20,
        check=True,
        capture_output=True,
    )


def dry_run(tmp_path, rl_file, accounts=EMAIL):
    out = subprocess.run(
        [NODE, str(SCRIPT), "--feed-cswap", "--dry-run", "--file", str(rl_file)],
        env=env_for(tmp_path, accounts),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    ).stdout
    return json.loads(out) if out.strip() else None


def test_reset_passed_reports_zero_without_reset_and_keeps_the_open_window(tmp_path):
    now = time.time()
    rl = tmp_path / "rl.json"
    write_rl(
        rl, five={"pct": 42, "resetsAt": now - 60}, seven={"pct": 61, "resetsAt": now + 86_400}
    )
    doc = dry_run(tmp_path, rl)
    row = doc["accounts"][0]
    assert doc["schemaVersion"] == 1
    assert (
        row["usageStatus"] == "ok"
        and 0 <= row["usageAgeSeconds"] < 20
        and row["organizationUuid"] == ""
    )
    assert row["usage"]["fiveHour"] == {"pct": 0}
    assert row["usage"]["sevenDay"]["pct"] == 61
    assert row["usage"]["sevenDay"]["resetsAt"].endswith("Z")


def test_weekly_reset_passed_reports_zero_too(tmp_path):
    now = time.time()
    rl = tmp_path / "rl.json"
    write_rl(rl, five={"pct": 10, "resetsAt": now - 7_200}, seven={"pct": 95, "resetsAt": now - 1})
    usage = dry_run(tmp_path, rl)["accounts"][0]["usage"]
    assert usage == {"fiveHour": {"pct": 0}, "sevenDay": {"pct": 0}}


def test_no_file_does_nothing(tmp_path):
    stub_dir, log = stub_cswap(tmp_path)
    (tmp_path / ".claude").mkdir()
    subprocess.run(
        [NODE, str(SCRIPT), "--feed-cswap", "--file", str(tmp_path / "missing.json")],
        env=env_for(tmp_path, stub_dir=stub_dir),
        timeout=20,
        check=True,
    )
    assert not log.exists()
    assert dry_run(tmp_path, tmp_path / "missing.json") is None


def test_unlisted_account_is_not_fed(tmp_path):
    now = time.time()
    rl = tmp_path / "rl.json"
    write_rl(rl, five={"pct": 5, "resetsAt": now + 600}, email="other@example.test")
    assert dry_run(tmp_path, rl) is None


def test_record_merges_the_reading_and_feeds_cswap_once(tmp_path):
    stub_dir, log = stub_cswap(tmp_path)
    (tmp_path / ".claude").mkdir()
    # Only oauthAccount is read; a real .claude.json carries no credential either.
    (tmp_path / ".claude.json").write_text(
        json.dumps({"oauthAccount": {"emailAddress": EMAIL, "organizationUuid": None}})
    )
    reset = int(time.time()) + 3_600
    rate_limits = {
        "five_hour": {"used_percentage": 37.5, "resets_at": reset},
        "seven_day": {"used_percentage": 70, "resets_at": reset + 86_400},
    }
    bind_session(tmp_path, "s1", EMAIL, rate_limits)
    run = [
        NODE,
        str(SCRIPT),
        "--record-rate-limits",
        str(tmp_path / ".claude.json"),
        json.dumps(rate_limits),
        "s1",
    ]
    subprocess.run(run, env=env_for(tmp_path, stub_dir=stub_dir), timeout=20, check=True)

    stored = json.loads((tmp_path / ".claude" / ".we-rate-limits.json").read_text())
    (entry,) = stored["accounts"].values()
    assert entry["email"] == EMAIL and entry["organizationUuid"] == ""
    assert entry["fiveHour"] == {"pct": 37.5, "resetsAt": reset}
    assert log.with_suffix(".log.args").read_text().split() == [
        "import-usage",
        "-",
        "--hold",
        "180",
    ]
    fed = json.loads(log.read_text())
    assert fed["accounts"][0]["usage"]["fiveHour"]["pct"] == 37.5

    # A second session within the minute records but does not feed again.
    log.unlink()
    subprocess.run(run, env=env_for(tmp_path, stub_dir=stub_dir), timeout=20, check=True)
    assert not log.exists()


def test_render_without_the_opt_in_spawns_nothing(tmp_path):
    (tmp_path / ".claude").mkdir()
    payload = json.dumps(
        {"session_id": "s1", "rate_limits": {"five_hour": {"used_percentage": 1, "resets_at": 1}}}
    )
    env = env_for(tmp_path, accounts="")
    subprocess.run(
        [NODE, str(SCRIPT)],
        input=payload,
        env=env,
        text=True,
        timeout=20,
        check=True,
        capture_output=True,
    )
    assert not list((tmp_path / ".claude").glob(".we-rate-limits*"))


@pytest.mark.skipif(not shutil.which("cswap"), reason="format probe needs claude-swap")
def test_document_is_accepted_by_cswap_import_usage(tmp_path):
    """Real `cswap import-usage` against a throwaway store holding one fake account."""
    home = tmp_path / "home"
    store = home / ".local" / "share" / "claude-swap"
    store.mkdir(parents=True)
    (store / "sequence.json").write_text(
        json.dumps(
            {
                "accounts": {
                    "1": {
                        "email": EMAIL,
                        "organizationUuid": "",
                        "organizationName": "",
                        "uuid": "00000000-0000-0000-0000-000000000001",
                        "added": "2026-10-31T00:00:00Z",
                    }
                },
                "activeAccountNumber": 1,
                "sequence": [1],
                "lastUpdated": "2026-10-31T00:00:00Z",
            }
        )
    )
    now = time.time()
    rl = tmp_path / "rl.json"
    write_rl(
        rl, five={"pct": 42, "resetsAt": now - 60}, seven={"pct": 61, "resetsAt": now + 86_400}
    )
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps(dry_run(tmp_path, rl)))
    env = env_for(home)
    out = subprocess.run(
        ["cswap", "import-usage", str(doc), "--hold", "180"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    assert "1 adopted" in out.stderr
    row = json.loads((store / "cache" / "usage.json").read_text())["accounts"]["1"]
    assert row["lastGood"]["five_hour"] == {"pct": 0.0}
    assert row["lastGood"]["seven_day"]["pct"] == 61.0


def test_render_without_a_reading_leaves_the_slot_free(tmp_path):
    (tmp_path / ".claude").mkdir()
    payload = json.dumps({"session_id": "s1"})
    subprocess.run(
        [NODE, str(SCRIPT)],
        input=payload,
        env=env_for(tmp_path),
        text=True,
        timeout=20,
        check=True,
        capture_output=True,
    )
    assert not list((tmp_path / ".claude").glob(".we-rate-limits*"))


def wait_for(predicate, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def binding_of(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def test_a_session_that_saw_another_account_never_records_again(tmp_path):
    """Starts under A, cswap activates B, then A again: its reading of B never lands on A."""
    stub_dir, log = stub_cswap(tmp_path)
    (tmp_path / ".claude").mkdir()
    rl_file = tmp_path / ".claude" / ".we-rate-limits.json"
    binding = tmp_path / ".claude" / "we-rl-sessions" / "sA.json"
    reset = int(time.time()) + 3_600
    reading = {"five_hour": {"used_percentage": 89, "resets_at": reset}}

    set_active(tmp_path, EMAIL)
    render(tmp_path, "sA", {}, stub_dir)  # first render, no reading yet: binds A

    set_active(tmp_path, OTHER)
    render(tmp_path, "sA", reading, stub_dir)
    assert wait_for(lambda: rl_file.exists() or binding_of(binding).get("foreign"))
    assert not rl_file.exists(), "a reading of the session under A landed on B"

    set_active(tmp_path, EMAIL)
    render(tmp_path, "sA", reading, stub_dir)
    record(tmp_path, "sA", reading, stub_dir)
    assert not rl_file.exists(), "a reading taken under B landed on A"
    assert not log.exists()
    # The slot went back: a session that runs under B records in the same minute.
    set_active(tmp_path, OTHER)
    render(tmp_path, "sB", {}, stub_dir)
    render(tmp_path, "sB", {"five_hour": {"used_percentage": 3, "resets_at": reset}}, stub_dir)
    assert wait_for(rl_file.exists)
    (entry,) = json.loads(rl_file.read_text())["accounts"].values()
    assert entry["email"] == OTHER and entry["fiveHour"]["pct"] == 3


def test_a_reading_from_before_the_last_switch_is_dropped(tmp_path):
    """A -> B -> A between two checks: the session never saw B active, cswap's store tells."""
    stub_dir, log = stub_cswap(tmp_path)
    rl_file = tmp_path / ".claude" / ".we-rate-limits.json"
    now = time.time()
    reading = {"seven_day": {"used_percentage": 65, "resets_at": int(now) + 86_400}}
    bind_session(tmp_path, "s1", EMAIL, reading, seen_at=now - 40)
    set_active(tmp_path, EMAIL)

    for switch in (now - 10, now - 60):  # before the switch; before it settled
        switched_at(tmp_path, switch)
        record(tmp_path, "s1", reading, stub_dir)
        assert not rl_file.exists() and not log.exists()

    switched_at(tmp_path, now - 600)
    (tmp_path / ".claude" / ".we-cswap-feed.stamp").unlink()  # the next minute
    record(tmp_path, "s1", reading, stub_dir)
    (entry,) = json.loads(rl_file.read_text())["accounts"].values()
    assert entry["observedAt"] == pytest.approx(now - 40)
    assert 40 <= json.loads(log.read_text())["accounts"][0]["usageAgeSeconds"] < 70


def test_an_unreadable_cswap_store_lets_no_reading_pass(tmp_path):
    reading = {"seven_day": {"used_percentage": 65, "resets_at": int(time.time()) + 86_400}}
    bind_session(tmp_path, "s1", EMAIL, reading)
    set_active(tmp_path, EMAIL)
    switched_at(tmp_path, 0)
    for store in tmp_path.rglob("sequence.json"):
        store.write_text("{")
    record(tmp_path, "s1", reading, stub_cswap(tmp_path)[0])
    assert not (tmp_path / ".claude" / ".we-rate-limits.json").exists()


def test_a_response_with_the_same_numbers_renews_the_age_not_the_source(tmp_path):
    stub_dir, _log = stub_cswap(tmp_path)
    rl_file = tmp_path / ".claude" / ".we-rate-limits.json"
    path = tmp_path / ".claude" / "we-rl-sessions" / "s1.json"
    set_active(tmp_path, EMAIL)
    now = time.time()
    reading = {"seven_day": {"used_percentage": 65, "resets_at": int(now) + 86_400}}
    render(tmp_path, "s1", {}, stub_dir)
    first = now - 1_000
    seen = {"reading": reading_key(reading), "apiMs": 5, "since": first, "seenAt": first}
    path.write_text(json.dumps(binding_of(path) | seen))

    render(tmp_path, "s1", reading, stub_dir, api_ms=5)  # a redraw, no response
    assert binding_of(path)["seenAt"] == first and not rl_file.exists()

    switched_at(tmp_path, now - 500)  # the numbers are from before this switch
    render(tmp_path, "s1", reading, stub_dir, api_ms=9)
    assert binding_of(path)["seenAt"] >= now and binding_of(path)["since"] == first
    record(tmp_path, "s1", reading, stub_dir)
    assert not rl_file.exists()

    switched_at(tmp_path, now - 5_000)
    record(tmp_path, "s1", reading, stub_dir)
    (entry,) = json.loads(rl_file.read_text())["accounts"].values()
    assert entry["observedAt"] >= now


def test_an_old_reading_is_not_fed(tmp_path):
    rl = tmp_path / "rl.json"
    window = {"pct": 65, "resetsAt": time.time() + 86_400}
    write_rl(rl, seven=window, age=60)
    assert 60 <= dry_run(tmp_path, rl)["accounts"][0]["usageAgeSeconds"] < 80
    write_rl(rl, seven=window, age=200_000)
    assert dry_run(tmp_path, rl) is None


def test_a_reading_already_there_at_the_first_render_has_no_known_age(tmp_path):
    stub_dir, log = stub_cswap(tmp_path)
    (tmp_path / ".claude").mkdir()
    set_active(tmp_path, EMAIL)
    reading = {"five_hour": {"used_percentage": 5, "resets_at": int(time.time()) + 600}}
    render(tmp_path, "s1", reading, stub_dir)
    record(tmp_path, "s1", reading, stub_dir)
    assert not (tmp_path / ".claude" / ".we-rate-limits.json").exists() and not log.exists()


def test_an_older_reading_never_replaces_a_newer_one(tmp_path):
    stub_dir, _log = stub_cswap(tmp_path)
    rl_file = tmp_path / ".claude" / ".we-rate-limits.json"
    set_active(tmp_path, EMAIL)
    now, reset = time.time(), int(time.time()) + 3_600
    for session, pct, seen_at in (("new", 20, now - 5), ("old", 10, now - 90)):
        reading = {"five_hour": {"used_percentage": pct, "resets_at": reset}}
        bind_session(tmp_path, session, EMAIL, reading, seen_at)
        record(tmp_path, session, reading, stub_dir)
    (entry,) = json.loads(rl_file.read_text())["accounts"].values()
    assert entry["fiveHour"]["pct"] == 20


def test_record_without_a_bound_session_records_nothing(tmp_path):
    (tmp_path / ".claude").mkdir()
    set_active(tmp_path, EMAIL)
    rate_limits = {"five_hour": {"used_percentage": 5, "resets_at": int(time.time()) + 600}}
    subprocess.run(
        [
            NODE,
            str(SCRIPT),
            "--record-rate-limits",
            str(tmp_path / ".claude.json"),
            json.dumps(rate_limits),
            "unbound",
        ],
        env=env_for(tmp_path),
        timeout=20,
        check=True,
    )
    assert not (tmp_path / ".claude" / ".we-rate-limits.json").exists()


def test_a_resumed_session_binds_the_account_its_new_process_runs_under(tmp_path):
    """`--resume` after a switch keeps the session id but runs under B: its readings go to B."""
    stub_dir, _log = stub_cswap(tmp_path)
    (tmp_path / ".claude").mkdir()
    rl_file = tmp_path / ".claude" / ".we-rate-limits.json"
    folder = tmp_path / ".claude" / "we-rl-sessions"
    folder.mkdir()
    # The binding an earlier Claude Code process left under A.
    (folder / "sR.json").write_text(
        json.dumps({"email": EMAIL, "organizationUuid": "", "proc": "1:0"})
    )
    set_active(tmp_path, OTHER)
    reset = int(time.time()) + 3_600
    render(tmp_path, "sR", {}, stub_dir)
    render(tmp_path, "sR", {"five_hour": {"used_percentage": 9, "resets_at": reset}}, stub_dir)
    assert wait_for(rl_file.exists)
    (entry,) = json.loads(rl_file.read_text())["accounts"].values()
    assert entry["email"] == OTHER
    assert json.loads((folder / "sR.json").read_text())["email"] == OTHER
