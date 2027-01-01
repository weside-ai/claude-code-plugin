"""events_on_start.py: poller and tail only in a crew with `events:`; the poller's environment has
no `CLAUDE_*`; the socket and token go to the tail's environment only."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parent
SCRIPTS = HOOKS.parent / "scripts"
sys.path.insert(0, str(HOOKS))
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS / "command_center"))
import crew_circle  # noqa: E402
import event_poller  # noqa: E402
import event_tail  # noqa: E402
import events_on_start  # noqa: E402
import test_event_routes as ter  # noqa: E402  (its crew and project builder)
from test_crew import join  # noqa: E402

TOKEN = "tok-" + "q" * 24


class Spawned:
    """Records the detached starts of poller and tail; every other process runs for real."""

    def __init__(self, real):
        self.real = real
        self.calls: list[dict] = []

    def __call__(self, argv, *args, **kw):
        if not any(str(a).endswith(("event_poller.py", "event_tail.py")) for a in argv):
            return self.real(argv, *args, **kw)
        self.calls.append({"argv": list(argv), "env": dict(kw.get("env") or {})})
        return type("Proc", (), {"pid": 4242})()


@pytest.fixture
def spawned(monkeypatch):
    spy = Spawned(subprocess.Popen)
    monkeypatch.setattr(subprocess, "Popen", spy)
    return spy


def environ(tmp: Path, **extra) -> dict:
    return {
        "HOME": str(tmp),
        "PATH": "/usr/bin:/bin",
        "WE_STATE_DIR": str(tmp / "state"),
        "CLAUDE_CODE_MESSAGING_SOCKET": str(tmp / "s.sock"),
        "CLAUDE_CODE_MESSAGING_TOKEN": TOKEN,
        "CLAUDE_CONFIG_DIR": str(tmp / "cfg"),
        **extra,
    }


def test_nothing_without_an_events_block(tmp_path, spawned):
    root = tmp_path / "repo"
    (root / ".weside").mkdir(parents=True)
    (root / ".weside" / "config.json").write_text(json.dumps({"stack": []}))
    assert (
        events_on_start.start({"cwd": str(root)}, environ(tmp_path, WESIDE_COMPANION="Kiska"))
        == []
    )
    assert spawned.calls == []


def test_poller_without_claude_env_and_tail_with_the_socket(tmp_path, spawned):
    root = ter.project(tmp_path)
    said = events_on_start.start(
        {"cwd": str(root), "session_id": "sess-1"}, environ(tmp_path, WESIDE_COMPANION="Kiska")
    )
    assert said == ["events: poller 4242 started", "events: tail 4242 for kiska"]
    poller, tail = spawned.calls
    assert poller["argv"][1:3] == [str(event_poller.Path(event_poller.__file__).resolve()), "run"]
    assert not [k for k in poller["env"] if k.startswith("CLAUDE")]
    assert TOKEN not in " ".join(poller["argv"]) + json.dumps(poller["env"])
    assert tail["argv"][1] == str(Path(event_tail.__file__).resolve())
    assert TOKEN not in " ".join(tail["argv"])
    assert tail["env"]["CLAUDE_CODE_MESSAGING_TOKEN"] == TOKEN
    assert tail["env"]["CLAUDE_CODE_SESSION_ID"] == "sess-1"


def test_a_worker_or_a_session_without_a_member_gets_no_tail(tmp_path, spawned):
    root = ter.project(tmp_path)
    worker = events_on_start.start({"cwd": str(root)}, environ(tmp_path, WE_ROLE="worker"))
    assert worker == [] and spawned.calls == []  # a worker hosts no poller, gets no tail
    plain = events_on_start.start({"cwd": str(root)}, environ(tmp_path))
    assert plain[-1] == "events: no tail (this session is no crew member and no master)"


def test_a_failure_is_one_line_and_exit_0(tmp_path, monkeypatch, capsys):
    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(events_on_start, "start", boom)
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    assert events_on_start.main() == 0
    out, err = capsys.readouterr()
    assert (out, err.strip()) == ("", "events_on_start: skipped (RuntimeError: boom)")


def test_a_master_without_a_companion_gets_a_tail_a_worker_none(tmp_path, spawned):
    root = ter.project(tmp_path)
    said = events_on_start.start(
        {"cwd": str(root), "session_id": "sid-m"}, environ(tmp_path, WE_ROLE="master")
    )
    assert said == ["events: poller 4242 started", "events: tail 4242 for master"]
    assert spawned.calls[-1]["env"]["CLAUDE_CODE_SESSION_ID"] == "sid-m"
    spawned.calls.clear()
    assert events_on_start.start({"cwd": str(root)}, environ(tmp_path, WE_ROLE="worker")) == []
    assert spawned.calls == []


@pytest.fixture
def listed_repo(tmp_path, monkeypatch):
    """`make(events=None)`: a repo without a crew file, listed by the crew of `ter.project`."""
    monkeypatch.setenv("WE_STATE_DIR", str(tmp_path / "state"))

    def make(core: Path, events: dict | None = None) -> Path:
        repo = tmp_path / "infra"
        (repo / ".weside").mkdir(parents=True)
        config = {"events": events} if events is not None else {}
        (repo / ".weside" / "config.json").write_text(json.dumps(config))
        join(tmp_path / "state", core, repo)
        return repo

    return make


def test_a_listed_repo_leads_to_the_events_of_the_crew_repo(tmp_path, spawned, listed_repo):
    core = ter.project(tmp_path)
    infra = listed_repo(core)
    said = events_on_start.start(
        {"cwd": str(infra), "session_id": "sid-k"}, environ(tmp_path, WESIDE_COMPANION="Kiska")
    )
    assert said == ["events: poller 4242 started", "events: tail 4242 for kiska"]
    poller, tail = spawned.calls
    assert poller["argv"][-2:] == ["--root", str(core.resolve())]
    assert tail["argv"][-2:] == ["--root", str(core.resolve())]


def test_the_own_events_block_wins_over_the_main_repos(tmp_path, spawned, listed_repo):
    infra = listed_repo(ter.project(tmp_path), events={"routes": ter.ROUTES})
    events_on_start.start({"cwd": str(infra)}, environ(tmp_path, WESIDE_COMPANION="Kiska"))
    assert [c["argv"][-1] for c in spawned.calls] == [str(infra.resolve())] * 2


def test_a_listed_repo_of_a_crew_without_events_starts_nothing(tmp_path, spawned, listed_repo):
    core = ter.project(tmp_path)
    (core / ".weside" / "config.json").write_text(json.dumps({"stack": []}))
    infra = listed_repo(core)
    env = environ(tmp_path, WESIDE_COMPANION="Kiska")
    assert events_on_start.start({"cwd": str(infra)}, env) == []
    assert spawned.calls == []


def test_a_clear_hands_the_new_id_to_the_running_tail(tmp_path, spawned):
    """A `startup` hands nothing over: a `claude -p` started inside a session carries its socket."""
    root = ter.project(tmp_path)
    env = environ(tmp_path, WE_ROLE="master")
    left = event_tail.session_file(event_poller.events_dir(root, env), "s.sock")
    left.parent.mkdir(parents=True)
    left.write_text("sid-of-an-earlier-window")
    events_on_start.start({"cwd": str(root), "session_id": "sid-1", "source": "startup"}, env)
    assert not left.exists()
    events_on_start.start({"cwd": str(root), "session_id": "sid-2", "source": "clear"}, env)
    assert left.read_text() == "sid-2"
    events_on_start.start({"cwd": str(root), "session_id": "sid-3", "source": "compact"}, env)
    assert left.read_text() == "sid-2"


@pytest.fixture
def noted(tmp_path, monkeypatch):
    """`start(circle, **env)` in the crew's repo → what lies in the folder of the sessions' notes."""
    root = ter.project(tmp_path)
    monkeypatch.setenv("WE_STATE_DIR", str(tmp_path / "state"))
    folder = tmp_path / "state" / "crew" / "sessions"

    def start(circle, sid="sid-1", **env):
        config = {"weside": {"circle_id": circle}} if circle else {}
        (root / ".weside" / "config.json").write_text(json.dumps(config))
        given = {"cwd": str(root), "session_id": sid, "source": "startup"}
        assert events_on_start.start(given, environ(tmp_path, **env)) == []
        return {f.name: json.loads(f.read_text()) for f in folder.glob("*.json")}

    start.folder = folder
    return start


def test_a_session_of_a_crew_with_a_circle_notes_what_it_was_started_as(noted, spawned):
    """Without `events:` and for a worker too, which end the hook early; nothing else of the
    environment is in it."""
    pinned = {"WESIDE_COMPANION": "Kiska", "WE_ROLE": "master", "WE_ROLE_ID": "machinery"}
    assert noted(None, **pinned) == {} and not noted.folder.parent.exists()
    assert noted(5, **pinned) == {"sid-1.json": {"role": "machinery", "companion": "Kiska"}}
    noted(5, "sid-2", WE_ROLE="worker")
    assert noted(5, "sid-3")["sid-3.json"] == {"role": None, "companion": None}
    assert json.loads((noted.folder / "sid-2.json").read_text())["role"] == "worker"
    assert [noted.folder.parent.stat().st_mode & 0o777, noted.folder.stat().st_mode & 0o777] == [
        0o700
    ] * 2
    assert {f.stat().st_mode & 0o777 for f in noted.folder.glob("*.json")} == {0o600}
    assert set(noted(5, "../../out")) == {"sid-1.json", "sid-2.json", "sid-3.json"}
    os.utime(noted.folder / "sid-1.json", (1, 1))  # no collector runs here to drop it
    (noted.folder / ".pruned").unlink()
    assert "sid-1.json" not in noted(5, "sid-4")
    assert spawned.calls == []


def test_a_note_that_fails_takes_no_poller_with_it(tmp_path, spawned, monkeypatch, capsys):
    def boom(*_a):
        raise OSError("disk")

    monkeypatch.setattr(crew_circle, "note_session", boom)
    events_on_start.start({"cwd": str(ter.project(tmp_path))}, environ(tmp_path, WE_ROLE="master"))
    assert len(spawned.calls) == 2
    assert "OSError: disk" in capsys.readouterr().err


SIGN_IN = "Crew board not in sync with weside: sign-in rejected · run `weside auth login`"


@pytest.fixture
def said(tmp_path, monkeypatch, capsys):
    """`said(code, circle=5, **env)`: what the hook prints at a start with that reason in the file."""
    root = ter.project(tmp_path)
    state = tmp_path / "state"

    def start(code, circle=5, source="startup", **env):
        config = {"weside": {"circle_id": circle}} if circle else {}  # and no `events:`
        (root / ".weside" / "config.json").write_text(json.dumps(config))
        file = state / "crew" / "5.weside.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.unlink(missing_ok=True)
        if code is not None:
            reason = {"code": code, "text": "never shown"} if code else None
            file.write_text(json.dumps({"schema_version": 1, "reason": reason}))
        given = {"cwd": str(root), "session_id": "sid-1", "source": source}
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(given)))
        with monkeypatch.context() as patch:
            patch.setattr(os, "environ", environ(tmp_path, **env))
            assert events_on_start.main() == 0
        out, err = capsys.readouterr()
        assert err == ""
        return json.loads(out) if out else None

    return start


def test_a_rejected_sign_in_is_one_line_at_a_start_and_a_resume(said, spawned):
    line = {"systemMessage": SIGN_IN}
    assert said("login", WESIDE_COMPANION="Kiska") == line
    assert said("login", source="resume", WESIDE_COMPANION="Kiska") == line
    assert said("login") == line
    assert said("login", source="clear", WESIDE_COMPANION="Kiska") is None
    assert spawned.calls == []


def test_nothing_about_the_sign_in_where_it_helps_nobody(said, spawned):
    assert said("login", WE_ROLE="worker") is None
    assert said("login", WE_ROLE="worker", WESIDE_COMPANION="Kiska") is None  # a consultation
    assert said("login", circle=None, WESIDE_COMPANION="Kiska") is None
    for code in ("network", "", None):  # another reason, signed in, no file
        assert said(code, WESIDE_COMPANION="Kiska") is None
