#!/usr/bin/env python3
"""How much of the machine the crew may use: the target, the measurement against it, the answer
(docs/board.md § Limits).

**One file for the machine**, `<state dir>/crew/target.json` (mode 600), where the state directory
is `$WE_STATE_DIR`, else `~/.claude/we-state`: never a crew's own `state_dir`, so every caller of
this machine reads the same value. This file is its only reader and writer. It holds `percent`,
`set_at` (this machine's clock), `by` (`entry`: weside; `terminal`: `board.py load --set`), and of
the last applied entry its id, circle and `created_at`. Without a readable file the target is
DEFAULT. Reading, comparing and writing happen under `target.lock`.

**Measured** is the larger of two shares in whole percent: the mean of the memory samples against
the safe memory, and the CPU counter's rise against the safe share of the cores. The limits and
windows come from the crew's limits command (`pod.safe`); a command that prints none means no
target. A target set to 0 needs no measurement: it is `off` too where the last result is missing,
broken or a failed run's. `hooks/board/limits.py` keeps the samples; there is no value before the settling time has
passed, nor from samples older than STALE_S.

| State | When, first match | New work may start |
|---|---|---|
| `off` | target 0 | no |
| none | no measurement | unknown: the caller decides |
| `above` | measured over target + OVER | no |
| `reached` | measured at the target or over, or at 100 | no |
| `below` | else | yes |

**Order of the entries.** weside's `created_at` rises strictly, so an entry that is not later than
the last applied one of its circle is superseded. **A value set at the terminal** is compared with
an entry on this machine's clock alone: the tap was the entry file's time minus `age_ms`. That
holds because the carrier writes an entry's file only while it is missing, so its time and `age_ms`
come from the same hand-over. A `set_at` in the future (the clock was set back) does not count.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import flow_intervals as fi

DEFAULT = 65
OVER = 5
STALE_S = 300
KIND = "load_target"


def state_dir(env=None) -> Path:
    env = os.environ if env is None else env
    named = str(env.get("WE_STATE_DIR") or "").strip()
    return Path(named or "~/.claude/we-state").expanduser()


def path() -> Path:
    return state_dir() / "crew" / "target.json"


def whole(value, most: int | None = None) -> bool:
    """A whole number from 0 (to `most`); true and 6.0 are none."""
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return False
    return most is None or value <= most


def _num(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


# --- the file --------------------------------------------------------------------------------------


def read() -> dict | None:
    """The file's content; None when there is none or it holds no target."""
    try:
        found = json.loads(path().read_text(encoding="utf-8"))
        return found if whole(found["percent"], 100) else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def target() -> int:
    found = read()
    return DEFAULT if found is None else found["percent"]


@contextlib.contextmanager
def _locked():
    folder = path().parent
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(str(folder / "target.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _write(content: dict) -> None:
    target_file = path()
    fd, tmp = tempfile.mkstemp(prefix=".target.", dir=str(target_file.parent))  # mode 600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(content, fh)
        os.replace(tmp, target_file)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def set_target(percent: int, now: float | None = None) -> None:
    """A value set at this machine; the last entry's marks stay, so its order still holds."""
    if not whole(percent, 100):
        raise ValueError("a target is a whole number from 0 to 100")
    with _locked():
        kept = read() or {}
        marks = {k: kept[k] for k in ("entry_id", "circle", "created_at") if k in kept}
        at = time.time() if now is None else now
        _write({**marks, "percent": percent, "set_at": at, "by": "terminal"})


def apply(entry_id: str, circle: int, percent: int, created_at: datetime, tap: float) -> str:
    """Takes a checked entry of weside: `applied` (also one applied before) or `superseded`."""
    with _locked():
        kept = read() or {}
        if kept.get("entry_id") == entry_id:
            return "applied"
        last = fi.parse_ts(kept.get("created_at")) if kept.get("circle") == circle else None
        if last is not None and created_at <= last:
            return "superseded"
        set_at = kept.get("set_at")
        if kept.get("by") == "terminal" and _num(set_at) and tap < set_at <= time.time():
            return "superseded"
        _write(
            {
                "percent": percent,
                "set_at": time.time(),
                "by": "entry",
                "entry_id": entry_id,
                "circle": circle,
                "created_at": created_at.isoformat(),
            }
        )
        return "applied"


# --- the measurement -------------------------------------------------------------------------------


def safe_of(pod) -> dict | None:
    """The safe limits and windows a command printed in `pod`, with the CPU's limit in cores; None
    when they are not all there, which means the crew has no target."""
    pod = pod if isinstance(pod, dict) else {}
    safe = pod.get("safe")
    positive = ("memory_bytes", "cpu_share", "memory_window_s", "cpu_window_s")
    if not isinstance(safe, dict) or not all(_num(safe.get(k)) and safe[k] > 0 for k in positive):
        return None
    if safe["cpu_share"] > 1 or not _num(safe.get("settle_s")):
        return None
    cores = pod.get("cpu_limit_cores")
    out = {k: safe[k] for k in (*positive, "settle_s")}
    return {**out, "cpu_limit_cores": cores if _num(cores) and cores > 0 else None}


def keep(samples, at: float, pod, safe: dict) -> list:
    """The samples of the longer window with the one of `pod` added. A CPU counter that fell
    restarted: what was before it is dropped."""
    pod = pod if isinstance(pod, dict) else {}
    span = max(safe["memory_window_s"], safe["cpu_window_s"])
    kept = [
        s
        for s in (samples if isinstance(samples, list) else [])
        if isinstance(s, dict) and _num(s.get("at")) and at - span <= s["at"] < at
    ]
    now = {"at": at}
    for key, name in (("anon", "anon_bytes"), ("usage", "cpu_usage_usec")):
        if _num(pod.get(name)):
            now[key] = pod[name]
    if "usage" in now:
        before = [s["usage"] for s in kept if _num(s.get("usage"))]
        if before and now["usage"] < before[-1]:
            kept = []
    return [*kept, now] if len(now) > 1 else kept


def _share(used: float, limit: float, digits: int | None) -> dict:
    return {
        "percent": int(used / limit * 100 + 0.5),
        "used": int(used + 0.5) if digits is None else round(used, digits),
        "limit": int(limit) if digits is None else round(limit, digits),
    }


def _measured(samples: list, safe: dict) -> dict:
    """`{"memory"?, "cpu"?}` against the safe limits, from samples that are not empty."""
    newest = samples[-1]["at"]
    out = {}
    anon = [
        s["anon"]
        for s in samples
        if _num(s.get("anon")) and newest - s["at"] <= safe["memory_window_s"]
    ]
    if anon:
        out["memory"] = _share(sum(anon) / len(anon), safe["memory_bytes"], None)
    cpu = [s for s in samples if _num(s.get("usage")) and newest - s["at"] <= safe["cpu_window_s"]]
    cores = safe.get("cpu_limit_cores")
    if cores and len(cpu) > 1 and cpu[-1]["at"] > cpu[0]["at"]:
        used = (cpu[-1]["usage"] - cpu[0]["usage"]) / 1e6 / (cpu[-1]["at"] - cpu[0]["at"])
        out["cpu"] = _share(max(0.0, used), cores * safe["cpu_share"], 2)
    return out


def compare(percent: int, measured: int | None) -> str | None:
    if percent == 0:
        return "off"
    if measured is None:
        return None
    if measured > percent + OVER:
        return "above"
    return "reached" if measured >= min(percent, 100) else "below"


def may_start(state: str | None) -> bool | None:
    return None if state is None else state == "below"


def answer(found, now: float) -> dict | None:
    """The answer from a stored result of `limits.py`; None for a crew without a target, and
    without a usable result unless the target was set to 0.

    `safe` is the contract's `load.machine.safe`, None without a measurement; `gap` then says why
    (`warming_up`, `stale`, `not_measured`). `memory_now` is the last sample alone."""
    safe = found.get("safe") if isinstance(found, dict) else None
    kept = read()
    if not isinstance(safe, dict):
        ran = isinstance(found, dict) and isinstance(found.get("printed"), dict)
        if ran or kept is None or kept["percent"] != 0:
            return None
        found, safe = {}, {}
    percent = DEFAULT if kept is None else kept["percent"]
    out = {"target": percent, "measured": None, "tightest": None, "safe": None}
    out.update(gap="not_measured", age_s=None, memory_now=None)
    try:
        samples = [s for s in found.get("samples") or [] if _num(s.get("at"))]
        if samples:
            newest = samples[-1]["at"]
            out["age_s"] = max(0, int(now - newest))
            last = samples[-1].get("anon")
            if _num(last) and out["age_s"] <= STALE_S:
                out["memory_now"] = _share(last, safe["memory_bytes"], None)
            if out["age_s"] > STALE_S:
                out["gap"] = "stale"
            elif newest - samples[0]["at"] < safe["settle_s"]:
                out["gap"] = "warming_up"
            elif shares := _measured(samples, safe):
                tightest = max(shares, key=lambda k: shares[k]["percent"])
                window = safe[f"{tightest}_window_s"]
                out.update(gap=None, tightest=tightest, measured=shares[tightest]["percent"])
                out["safe"] = {
                    "percent": out["measured"],
                    "tightest": tightest,
                    "window_minutes": int(window // 60),
                    "memory": shares.get("memory"),
                    "cpu": shares.get("cpu"),
                }
    except (AttributeError, KeyError, TypeError, ArithmeticError):
        pass  # a broken result counts as no measurement
    out["state"] = compare(percent, out["measured"])
    out["may_start"] = may_start(out["state"])
    return out
