"""statusline.js shows the machine's CPU load beside RAM, from two readings of the counters."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

import pytest
from node_test_procs import real_node, reap

SCRIPT = Path(__file__).parent / "statusline.js"

NODE = real_node()

pytestmark = pytest.mark.skipif(NODE is None, reason="statusline.js needs node")


@pytest.fixture(autouse=True)
def _no_process_outlives_its_test(tmp_path):
    yield
    left = reap(tmp_path)
    assert left == 0, f"{left} processes with HOME under {tmp_path} outlived the test"


def render(tmp_path, cached=None):
    home = tmp_path / ".claude"
    home.mkdir(exist_ok=True)
    cache = home / ".we-statusline-cpu-cache.json"
    if cached is not None:
        cache.write_text(json.dumps(cached))
    env = {**os.environ, "HOME": str(tmp_path), "COLUMNS": "300", "PATH": str(tmp_path)}
    out = subprocess.run(
        [NODE, str(SCRIPT)],
        input=json.dumps({"workspace": {"current_dir": str(tmp_path)}}),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    ).stdout
    return re.sub(r"\x1b\[[0-9;]*m", "", out), json.loads(cache.read_text())


def test_the_first_render_has_no_load_and_the_next_reading_has_one(tmp_path):
    line, first = render(tmp_path)
    assert "RAM" in line and "CPU" not in line
    line, _ = render(
        tmp_path, {**first, "ts": 0, "idle": first["idle"] - 50, "total": first["total"] - 50}
    )
    assert re.search(r"RAM \d+% │ CPU \d+%", line)


def test_a_fresh_reading_of_another_session_is_reused(tmp_path):
    kept = {"ts": time.time() * 1000, "idle": 1, "total": 2, "pct": 42}
    line, after = render(tmp_path, kept)
    assert "CPU 42%" in line and after == kept


def test_counters_that_fell_after_a_reboot_give_no_load(tmp_path):
    line, after = render(tmp_path, {"ts": 0, "idle": 1e18, "total": 1e18, "pct": 42})
    assert "CPU" not in line and after["pct"] is None
