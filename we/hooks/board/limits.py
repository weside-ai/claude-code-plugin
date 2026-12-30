#!/usr/bin/env python3
"""How loaded the crew is, measured by one process for every caller (docs/board.md § Limits).

Runs the crew's `board.limits_command` (crew.py), which prints one JSON object with the parts `quota`,
`pod` and `resets` (their fields: docs/board.md § Limits),
and passes on the known fields. The load is the larger ratio, null while either is: a part whose
reading is missing or older than STALE_S shows `?` and its age, never a guess. Each reset gets a
`label` (weekday and time) in the crew's time zone.

Where the command prints `pod.safe` it also keeps the samples the target is measured from, and
`load` gets `target` (`scripts/command_center/load_target.py`).

**One owner of the measurement.** `measure` writes its result, a failure too, to
`<state dir>/crew/measured.json` (mode 600) and gives that back while it is younger than FRESH_S; the
/board pane and the crew document's collector both ask here, so the command runs once a minute
however many of them there are. A lock lets one caller measure; another one gets the last result
with its age and never waits. `last` only reads. The result names the crew and the command it came
from: one of another crew counts as none, since crews can share a state folder. A state folder
that cannot be written costs the sharing, not the reading.

Beside the command it reads each account's use (`accounts.py`) and switch points from claude-swap's
own store, without network or token renewal, and only when the crew has the command. Where CPU has
no mean between two readings, `cpu_gap` says why; it is never 0 for that.

Prints `{"off": true}` without a crew or without the setting (the header stays as it was),
`{"load": {…}}` on success, `{"error": "…"}` when the command fails, runs past TIMEOUT_S or prints
no JSON object.

Usage: limits.py --crew FILE
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

SCRIPTS = Path(__file__).resolve().parent.parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS / "command_center"))
sys.path.insert(0, str(SCRIPTS))

import accounts as accountslib  # noqa: E402
import crew as crewlib  # noqa: E402
import crew_circle  # noqa: E402
import load_target  # noqa: E402

# Below the pane's own wait on this script, so a slow command ends here with an error line.
TIMEOUT_S = 15
STALE_S = 3_600
RESETS_SHOWN = 2
SCHEMA_VERSION = 1
# Not `load.json`: sessions on an older version still write that one, without `safe` and `samples`.
RESULT, LOCK = "measured.json", "measured.lock"
FRESH_S = 60
CPU_SPAN_S = (30, 600)  # between two readings: a shorter mean jumps, a longer one is not "now"
CODES = ("not_measured", "warming_up", "stale", "failed")
# of a stored `pod`; the last two are made here, from the command's counter
MACHINE_FIELDS = (
    "memory_used_bytes",
    "memory_usable_bytes",
    "memory_reserved_bytes",
    "cpu_limit_cores",
    "cpu_used_cores",
    "cpu_gap",
)
clock = time.time


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:  # a whole number no float holds
        return None


def _part(raw, fields: tuple[str, ...], older: int = 0) -> dict:
    """One ratio part: `ratio`, `age_s`, `why` and the named extra fields; a ratio whose reading is
    older than STALE_S turns null. `older`: the seconds since the command ran."""
    if not isinstance(raw, dict):
        return {"ratio": None, "why": "no reading"}
    out = {
        k: raw[k] for k in fields if _num(raw.get(k)) is not None or isinstance(raw.get(k), str)
    }
    ratio, age = _num(raw.get("ratio")), _num(raw.get("age_s"))
    if older:
        age = (age or 0) + older
    out["ratio"] = ratio if ratio is not None and ratio >= 0 else None
    if age is not None:
        out["age_s"] = int(age)
    if out["ratio"] is not None and age is not None and age > STALE_S:
        out["ratio"] = None
        out["why"] = "reading stale"
    elif out["ratio"] is None:
        out["why"] = (
            raw["why"] if isinstance(raw.get("why"), str) and raw["why"].strip() else "no reading"
        )
    else:
        out.pop("why", None)
    return out


def _resets(raw, zone) -> list:
    out = []
    for r in raw if isinstance(raw, list) else []:
        if (
            not isinstance(r, dict)
            or not isinstance(r.get("name"), str)
            or not isinstance(r.get("at"), str)
        ):
            continue
        try:
            at = datetime.fromisoformat(r["at"].replace("Z", "+00:00"))
        except ValueError:
            continue
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        out.append(
            (
                at,
                {
                    "name": r["name"],
                    "at": r["at"],
                    "label": at.astimezone(zone).strftime("%a %H:%M"),
                },
            )
        )
    return [r for _at, r in sorted(out, key=lambda pair: pair[0])][:RESETS_SHOWN]


def code(raw, part: dict) -> str | None:
    """Why `part`, made of `raw`, has no ratio, in a word of CODES; None when it has one."""
    if part["ratio"] is not None:
        return None
    if part["why"] == "reading stale":
        return "stale"
    said = raw.get("code") if isinstance(raw, dict) else None
    return said if said in CODES else "not_measured"


def load(printed: dict, zone=timezone.utc, older: int = 0) -> dict:
    quota = _part(printed.get("quota"), ("window", "why"), older)
    pod = _part(printed.get("pod"), ("sessions", "max_sessions", "why", *MACHINE_FIELDS), older)
    ratios = [quota["ratio"], pod["ratio"]]
    return {
        "value": max(ratios) if None not in ratios else None,
        "quota": quota,
        "pod": pod,
        "resets": _resets(printed.get("resets"), zone),
    }


def argv_of(command: str, repo: Path) -> list[str] | None:
    """The command line split like a shell's (no shell runs it); a relative first word that names a
    file in the crew's repo counts from there."""
    try:
        argv = shlex.split(command)
    except ValueError:
        return None
    if not argv:
        return None
    if not argv[0].startswith("/") and "/" in argv[0] and (repo / argv[0]).is_file():
        argv[0] = str(repo / argv[0])
    return argv


class _Job(NamedTuple):
    crew_path: Path
    command: str
    folder: Path  # where the result lies


def _job(crew_path: Path):
    """The crew's measurement, or the line to print instead."""
    try:
        crew = crewlib.load(crew_path)
        folder = crew_circle.folder(crewlib.state_dir(crew_path, crew))
    except crewlib.CrewError as exc:
        return {"error": f"crew: {exc}"}
    command = (crew.get("board") or {}).get("limits_command")
    return {"off": True} if command is None else _Job(crew_path.resolve(), command, folder)


# --- one measurement -------------------------------------------------------------------------------


def _printed(job: _Job) -> dict:
    """`{"printed": the command's JSON object}`, or the error line."""
    repo = job.crew_path.parent.parent
    argv = argv_of(job.command, repo)
    if not argv:
        return {"error": "board.limits_command is no command line"}
    try:
        # a session of its own: at the timeout what the command started ends with it, or every
        # minute would leave one more process behind
        run = subprocess.Popen(
            argv,
            cwd=repo,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError as exc:
        return {"error": f"limits command: {exc.strerror or exc}"}
    with run:
        try:
            out, err = run.communicate(timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return {"error": f"limits command ran past {TIMEOUT_S} s"}
        except ValueError:
            return {"error": "limits command printed no JSON"}
        finally:
            if run.returncode is None:
                with contextlib.suppress(OSError):
                    os.killpg(run.pid, signal.SIGKILL)
    return _parsed(run.returncode, out, err)


def _whole(digits: str) -> int:
    """A whole number of the command's output; one that no float holds makes it no output."""
    if math.isinf(float(digits)):
        raise ValueError("number out of range")
    return int(digits)


def _parsed(returncode: int, out: str, err: str) -> dict:
    if returncode != 0:
        tail = (err.strip().splitlines() or [""])[-1][:120]
        return {"error": f"limits command exit {returncode}" + (f": {tail}" if tail else "")}
    try:
        printed = json.loads(out, parse_int=_whole)
        json.dumps(printed, ensure_ascii=False).encode()  # a lone surrogate is no text
    except (ValueError, RecursionError):
        return {"error": "limits command printed no JSON"}
    if not isinstance(printed, dict):
        return {"error": "limits command printed no JSON object"}
    return {"printed": printed}


def _cswap(argv, check=False, **kwargs):
    """`subprocess.run` on the default profile's store, whichever profile the caller runs in."""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    return subprocess.run(argv, check=check, env=env, stdin=subprocess.DEVNULL, **kwargs)


def _switch_points() -> tuple | None:
    """claude-swap's two general switch points, (threshold, weeklyThreshold); None: not read."""
    binary = shutil.which("cswap")
    if not binary:
        return None
    try:
        argv = [binary, "config", "list", "--json"]
        done = _cswap(argv, capture_output=True, text=True, timeout=accountslib.TIMEOUT_S)
        found = {s["key"]: s["value"] for s in json.loads(done.stdout)["settings"]}
        return found["autoswitch.threshold"], found["autoswitch.weeklyThreshold"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None


def _accounts(read: dict, points: tuple | None) -> list:
    """Each account as its number, two flags, times and shares. The switch point follows
    claude-swap's own rule (`lines.py` window_line): the account's threshold, else the general one;
    over 7 days the weekly one for every account once that is set."""
    out = []
    for a in read["accounts"]:
        five = _num(a["threshold"])
        weekly = None
        if points is not None:
            five = _num(points[0]) if five is None else five
            weekly = five if points[1] is None else _num(points[1])
        spans = ((5, a["five_hour"], five), (168, a["seven_day"], weekly))
        out.append(
            {
                "number": a["number"],
                "active": a["active"],
                "enabled": a["in_rotation"],
                "measured_at": a["measured_at"],
                "windows": [
                    {
                        "hours": hours,
                        "used_percent": _num(w["pct"]),
                        "resets_at": w["resets_at"],
                        "line_percent": line,
                    }
                    for hours, w, line in spans
                    if _num(w["pct"]) is not None
                ],
            }
        )
    return out


def _cpu(pod: dict, at: float, last) -> tuple:
    """(the cores in use since the last reading or why there are none, the reading to keep)."""
    usage = _num(pod.get("cpu_usage_usec"))
    if usage is None:
        return {"cpu_gap": "not_read"}, last
    now = {"at": at, "usage_usec": usage}
    span = at - last["at"] if last else 0
    if not CPU_SPAN_S[0] <= span <= CPU_SPAN_S[1]:
        return {"cpu_gap": "first_reading"}, now
    if usage < last["usage_usec"]:
        return {"cpu_gap": "counter_reset"}, now
    return {"cpu_used_cores": round((usage - last["usage_usec"]) / 1e6 / span, 2)}, now


def _side_by_side(calls: dict) -> dict:
    """name → result of each call, all at once; one that is not back in time is not in it."""
    out: dict = {}

    def run(name, call):
        with contextlib.suppress(Exception):  # not in `out`: not read
            out[name] = call()

    threads = [threading.Thread(target=run, args=c, daemon=True) for c in calls.items()]
    end = time.monotonic() + TIMEOUT_S + 1  # the command's own timeout speaks first
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0, end - time.monotonic()))
    return dict(out)


def _measured(job: _Job, before: dict | None) -> dict:
    at = clock()
    got = _side_by_side(
        {
            "command": lambda: _printed(job),
            "accounts": lambda: accountslib.read(run=_cswap),
            "points": _switch_points,
        }
    )
    out = got.get("command") or {"error": "limits command: not read"}
    last = before.get("cpu") if before else None
    # a failed run keeps what the last good one told of the safe limits
    safe = before.get("safe") if before else None
    samples = before.get("samples") if before else None
    if "printed" in out:
        pod = out["printed"].get("pod")
        safe = load_target.safe_of(pod)
        samples = load_target.keep(samples, at, pod, safe) if safe else []
        printed = {k: out["printed"].get(k) for k in ("quota", "pod", "resets")}
        if isinstance(printed["pod"], dict):
            cpu, last = _cpu(printed["pod"], at, last)
            printed["pod"] = {**printed["pod"], "cpu_used_cores": None, "cpu_gap": None, **cpu}
        out = {"printed": printed}
    read = got.get("accounts") or {"accounts": [], "gap": "accounts: not read"}
    return {
        "schema_version": SCHEMA_VERSION,
        "crew": crewlib.crew_id(job.crew_path),
        "crew_file": str(job.crew_path),
        "command": job.command,
        "at": at,
        **out,
        "cpu": last,
        "safe": safe,
        "samples": samples,
        "accounts": _accounts(read, got.get("points")),
        "accounts_gap": read["gap"],
    }


# --- the stored result -----------------------------------------------------------------------------


def _stored(job: _Job) -> dict | None:
    """The last result of this crew's command; None when there is none, or a broken one."""
    try:
        found = json.loads((job.folder / RESULT).read_text(encoding="utf-8"))
        if found["schema_version"] != SCHEMA_VERSION or found["command"] != job.command:
            return None
        if _num(found["at"]) is None or not isinstance(found["accounts"], list):
            return None
        if not isinstance(found.get("printed"), dict) and not isinstance(found.get("error"), str):
            return None
        if found["cpu"] is not None:
            found["cpu"] = {k: float(found["cpu"][k]) for k in ("at", "usage_usec")}
        # a worktree has the crew file at a path of its own; git is asked only then
        same = found["crew_file"] == str(job.crew_path)
        return found if same or found["crew"] == crewlib.crew_id(job.crew_path) else None
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError, RecursionError):
        return None  # whatever is wrong with it: the next measurement replaces it


def age(found: dict, now: float) -> int:
    return max(0, int(now - found["at"]))


def _fresh(found: dict | None) -> bool:
    return found is not None and 0 <= clock() - found["at"] < FRESH_S


@contextlib.contextmanager
def _lock(folder: Path):
    """Whether this caller measures: False while another one does. A folder that takes no lock
    holds nobody up."""
    fd, mine = None, True
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(str(folder / LOCK), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        mine = False
    except OSError as exc:
        print(f"limits: {folder}: no lock ({exc.strerror or exc})", file=sys.stderr)
    try:
        yield mine
    finally:
        if fd is not None:
            os.close(fd)


def _save(folder: Path, result: dict) -> None:
    try:
        fd, tmp = tempfile.mkstemp(prefix=f".{RESULT}.", dir=str(folder))  # mode 600
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(result))  # `json.dump` gives up on nesting `json.loads` read
            os.replace(tmp, folder / RESULT)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError as exc:
        print(f"limits: {folder / RESULT}: not written ({exc.strerror or exc})", file=sys.stderr)


def last(crew_path: Path) -> dict | None:
    """The last result as stored, None without one, `{"off": True}` without a command, or
    `{"error": …}` alone when the crew file cannot be read. Runs no command."""
    job = _job(crew_path)
    return _stored(job) if isinstance(job, _Job) else job


def measure(crew_path: Path) -> dict:
    """The result as of now: the stored one while it is fresh, else measured here."""
    job = _job(crew_path)
    if not isinstance(job, _Job):
        return job
    found = _stored(job)
    if _fresh(found):
        return found
    with _lock(job.folder) as mine:
        found = _stored(job)  # another caller may have finished since
        if not mine:
            return found or {"error": "limits command: its first run is not done yet"}
        if not _fresh(found):
            found = _measured(job, found)
            _save(job.folder, found)
        return found


def run(crew_path: Path) -> dict:
    found = measure(crew_path)
    if "printed" not in found:
        return {k: found[k] for k in ("off", "error") if k in found}
    zone = crewlib.time_zone(crew_path.resolve().parent.parent)
    out = load(found["printed"], zone, age(found, clock()))
    got = load_target.answer(found, clock())
    if got:
        out["target"] = {
            "percent": got["target"],
            **{k: got[k] for k in ("measured", "tightest", "state")},
        }
    return {"load": out}


def main(argv: list[str]) -> int:
    given = argv[1] if len(argv) >= 2 and argv[0] == "--crew" else None
    print(json.dumps(run(Path(given)) if given else {"off": True}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
