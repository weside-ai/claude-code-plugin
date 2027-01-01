"""zentrale.py: the gh cache through a fake `gh` on PATH, the gaps, the schemas, read-only, fast."""

from __future__ import annotations

import fcntl
import functools
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import accounts  # noqa: E402
import board as boardlib  # noqa: E402
import ci_state  # noqa: E402
import crew_terminal_answers  # noqa: E402
import gh_source  # noqa: E402
import open_ends  # noqa: E402
import weside_view  # noqa: E402
import zentrale  # noqa: E402
from test_open_ends import UNTIL, at, ctx, make_board, pr, question  # noqa: E402

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_GH_DIR"]
with open(os.path.join(d, "calls"), "a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\n")
if open(os.path.join(d, "mode")).read().strip() == "rate":
    sys.stderr.write("API rate limit exceeded\n")
    sys.exit(1)
body = json.loads(sys.stdin.read() or "{}")
name = "list" if "pullRequests(" in body.get("query", "") else "states"
print(open(os.path.join(d, name + ".json")).read())
"""


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A crew repo with a stamped board, a fake gh and an empty state dir."""
    repo = tmp_path / "repo"
    (repo / ".weside").mkdir(parents=True)
    state = tmp_path / "state"
    state.mkdir()
    crew = {
        "version": 2,
        "roles": {"coordinator": "coord"},
        "members": {"coord": {"name": "Coord"}},
    }
    (repo / ".weside" / "crew.json").write_text(json.dumps(crew))
    monkeypatch.setenv("WE_STATE_DIR", str(state))
    make_board(state, owner_queue=[question("Q4", 50, key_title="tit\x1b[31mle\x07")])
    gh = tmp_path / "gh-bin"
    gh.mkdir()
    (gh / "gh").write_text(FAKE_GH)
    (gh / "gh").chmod(0o755)
    (gh / "mode").write_text("ok")
    one = pr(22, [ctx("test", conclusion="FAILURE", done="2026-04-01T11:30:00Z")])
    (gh / "list.json").write_text(
        json.dumps(
            {
                "data": {
                    "repository": {
                        "defaultBranchRef": {
                            "name": "main",
                            "target": {
                                "oid": "d" * 40,
                                "statusCheckRollup": {
                                    "state": "SUCCESS",
                                    "contexts": {"nodes": []},
                                },
                            },
                        },
                        "pullRequests": {"nodes": [{"number": 22}]},
                    }
                }
            }
        )
    )
    (gh / "states.json").write_text(json.dumps({"data": {"repository": {"pr22": one}}}))
    monkeypatch.setenv("FAKE_GH_DIR", str(gh))
    monkeypatch.setenv("PATH", f"{gh}{os.pathsep}{os.environ['PATH']}")
    return {"repo": repo, "state": state, "gh": gh, "cache": tmp_path / "cache"}


# build binds `ci_source.CACHE` as its default at import: a CLI test hands its own cache in
BUILD = zentrale.build


def zbuild(w, until=UNTIL, **kw):
    kw.setdefault("cswap", str(w["gh"] / "no-cswap"))
    return zentrale.build(
        until=until,
        cwd=w["repo"],
        cache=w["cache"],
        agents=[],
        repos=["acme/app"],
        gh_reader=lambda *_a: ["test"],
        **kw,
    )


def gh_calls(w) -> int:
    path = w["gh"] / "calls"
    return len(path.read_text().splitlines()) if path.exists() else 0


# --- AC 9 ------------------------------------------------------------------------------------


def test_cache_and_unread_sources(world):
    first = zbuild(world)
    asked = gh_calls(world)
    assert asked == 2  # the PR list, then the PR states
    assert [r["item"] for r in first["sections"]["red"]] == ["acme/app#22"]
    (world["gh"] / "mode").write_text("rate")
    second = zbuild(world, UNTIL + timedelta(seconds=20))
    assert gh_calls(world) == asked  # inside the TTL GitHub is not asked
    assert second["sources"]["github acme/app"] == first["sources"]["github acme/app"]
    assert first["sources"]["github acme/app"]["fetched_at"]
    assert (world["cache"].stat().st_mode & 0o777) == 0o700
    third = zbuild(world, UNTIL + timedelta(seconds=gh_source.TTL_S + 5))
    assert "PRs acme/app: not read (gh: API rate limit exceeded)" in third["gaps"]
    assert third["sources"]["github acme/app"]["gap"] == "gh: API rate limit exceeded"
    assert [r["item"] for r in third["sections"]["owner"]] == ["Q4"]  # the board sections stay
    for name in ("board", "github acme/app", "main", "sessions", "accounts"):
        src = third["sources"][name]
        assert src["fetched_at"] or src["gap"], name


def test_cli_exits_zero_on_unread_sources(world, monkeypatch, capsys):
    (world["gh"] / "mode").write_text("rate")
    monkeypatch.chdir(world["repo"])
    monkeypatch.setattr(zentrale.worker_launch, "sessions", list)
    monkeypatch.setattr(gh_source, "repos_of", lambda *_a: ["acme/app"])
    monkeypatch.setattr(zentrale, "build", functools.partial(BUILD, cache=world["cache"]))
    assert zentrale.main(["--json", "--until", "2026-04-01T12:00:00Z"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert any(g.startswith("PRs acme/app: not read") for g in doc["gaps"])


# --- repos ---------------------------------------------------------------------------------

FAKE_GH_BY_REPO = r"""#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE_GH_DIR"]
body = json.loads(sys.stdin.read() or "{}")
name = body.get("variables", {}).get("name", "")
with open(os.path.join(d, "calls"), "a") as fh:
    fh.write(name + "\n")
kind = "list" if "pullRequests(" in body.get("query", "") else "states"
path = os.path.join(d, name + "." + kind + ".json")
empty = {"list": {"data": {"repository": {"pullRequests": {"nodes": []}}}},
         "states": {"data": {"repository": {}}}}
print(open(path).read() if os.path.exists(path) else json.dumps(empty[kind]))
"""


def git_repo(path: Path, origin: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    for args in (["init", "-q"], ["remote", "add", "origin", origin]):
        subprocess.run(["git", "-C", str(path), *args], check=True)


@pytest.fixture
def crew_repos(world):
    """The world's crew repo with origin acme/app; the fake gh has PR #7 only in acme/infra."""
    git_repo(world["repo"], "https://github.com/acme/app.git")
    gh = world["gh"]
    (gh / "gh").write_text(FAKE_GH_BY_REPO)
    seven = pr(7, [ctx("test")], body="Story: ABC-7\n\nuser merge: secrets\n")
    (gh / "infra.list.json").write_text(
        json.dumps({"data": {"repository": {"pullRequests": {"nodes": [{"number": 7}]}}}})
    )
    (gh / "infra.states.json").write_text(json.dumps({"data": {"repository": {"pr7": seven}}}))
    return world


def write_crew(w, *repos) -> None:
    crew = {
        "version": 2,
        "roles": {"coordinator": "coord"},
        "members": {"coord": {"name": "Coord"}},
        "repos": list(repos),
    }
    (w["repo"] / ".weside" / "crew.json").write_text(json.dumps(crew))


def zentrale_cli(w, monkeypatch, capsys, cache: str) -> dict:
    monkeypatch.chdir(w["repo"])
    monkeypatch.setattr(zentrale.worker_launch, "sessions", list)
    monkeypatch.setattr(zentrale, "build", functools.partial(BUILD, cache=w["cache"] / cache))
    monkeypatch.setattr(gh_source.fr, "required_checks", lambda *_a: [])
    monkeypatch.setattr(accounts, "read", lambda *_a: {"state": "ok", "accounts": []})
    assert zentrale.main(["--json", "--until", "2026-04-01T12:00:00Z"]) == 0
    return json.loads(capsys.readouterr().out)


def test_the_crews_repos_feed_the_sections(crew_repos, monkeypatch, capsys):
    """AC 1: the real `repos_of` reads `repos`; unlisted, acme/infra is never asked."""
    write_crew(crew_repos, "acme/infra")
    named = zentrale_cli(crew_repos, monkeypatch, capsys, "with")
    assert "acme/infra#7" in [r["item"] for r in named["sections"]["waiting"]]
    assert "acme/infra#7" not in [r["item"] for r in named["sections"]["owner"]]
    assert "github acme/infra" in named["sources"]
    write_crew(crew_repos)
    (crew_repos["gh"] / "calls").unlink()
    plain = zentrale_cli(crew_repos, monkeypatch, capsys, "without")
    assert "acme/infra#7" not in [r["item"] for r in plain["sections"]["waiting"]]
    assert "github acme/infra" not in plain["sources"]
    assert (crew_repos["gh"] / "calls").read_text().split() == ["app"]


def test_repos_of_orders_origin_then_the_crews_repos_then_extra_repos_each_once(world):
    """`repos` goes through `norm_slug`: a spelling of the origin's slug adds nothing."""
    git_repo(world["repo"], "git@github.com:Acme/App.git")
    git_repo(world["repo"].parent / "zed", "https://github.com/acme/zed")
    crew_path = world["repo"] / ".weside" / "crew.json"
    crew = {
        "members": {"coord": {"name": "Coord", "workplace": ".", "extra_repos": ["../zed"]}},
        "repos": ["ACME/app.git", "acme/infra", "acme/zed", "acme/infra"],
    }
    assert gh_source.repos_of(crew_path, crew) == ["acme/app", "acme/infra", "acme/zed"]
    del crew["repos"]
    assert gh_source.repos_of(crew_path, crew) == ["acme/app", "acme/zed"]


def test_the_repos_of_a_crew_on_another_host_are_not_asked_of_github(world):
    git_repo(world["repo"], "git@gitlab.example.com:acme/app.git")
    crew = {"members": {}, "repos": ["acme/infra"]}
    assert gh_source.repos_of(world["repo"] / ".weside" / "crew.json", crew) == []


# --- warning 2: the first draw waits on no slow source --------------------------------------


def test_fast_build_reads_no_slow_source(world):
    def boom(*_a, **_k):
        raise AssertionError("a slow source was read")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gh_source, "read_all", boom)
        mp.setattr(ci_state, "main_state", boom)
        mp.setattr(accounts, "read", boom)
        cold = zbuild(world, fast=True)
    assert {"github: loading", "main: loading", "accounts: loading"} <= set(cold["gaps"])
    assert [r["item"] for r in cold["sections"]["owner"]] == ["Q4"]
    zbuild(world)  # a full build keeps its slow answers
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gh_source, "read_all", boom)
        warm = zbuild(world, fast=True)
    assert [r["item"] for r in warm["sections"]["red"]] == ["acme/app#22"]
    assert warm["sources"]["github acme/app"]["fetched_at"]


# --- AC 10 -----------------------------------------------------------------------------------

SNAPSHOT = {
    "zentrale": [
        "schema_version",
        "project",
        "built_at",
        "fast",
        "header",
        "weside",
        "companions",
        "gaps",
        "sources",
        "sections",
    ],
    "sections": ["owner", "red", "waiting", "working", "ci", "accounts"],
    "row": [*open_ends.ROW_FIELDS, "age"],
    "open_ends": [
        "schema_version",
        "project",
        "built_at",
        "header",
        "gaps",
        "attribution",
        "rows",
    ],
    "ci": ["repos", "locks"],
    "accounts": ["schema_version", "state", "gap", "accounts", "red"],
    "account": list(accounts.ALLOWED),
}


def tree_digest(folder: Path) -> dict:
    return {
        str(p.relative_to(folder)): (
            hashlib.sha256(p.read_bytes()).hexdigest(),
            p.stat().st_mtime_ns,
        )
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def test_no_test_result_yet_is_a_gap_and_not_red(world, monkeypatch):
    main = {"state": "awaiting", "line": "main: no test result yet", "fetched_at": at(1)}
    monkeypatch.setattr(ci_state, "main_state", lambda *_a, **_k: main)
    doc = zbuild(world)
    assert "main: no test result yet" in doc["gaps"]
    assert "main" not in {r["item"] for r in doc["sections"]["red"]}
    assert doc["sources"]["main"] == {"fetched_at": at(1), "gap": None}


def test_schema_snapshots_read_only(world, tmp_path):
    before = tree_digest(world["state"])
    doc = zbuild(world)
    assert tree_digest(world["state"]) == before  # board and logs untouched
    assert list(doc) == SNAPSHOT["zentrale"] and doc["schema_version"] == zentrale.SCHEMA_VERSION
    assert list(doc["sections"]) == SNAPSHOT["sections"]
    for key in ("owner", "red"):
        for r in doc["sections"][key]:
            assert list(r) == SNAPSHOT["row"]
    assert list(doc["sections"]["ci"]) == SNAPSHOT["ci"]
    opened = open_ends.build(None, None, {}, UNTIL)
    assert list(opened) == SNAPSHOT["open_ends"] and opened["schema_version"] == 1
    payload = {
        "schemaVersion": 1,
        "storeOnly": True,
        "accounts": [{"email": "a@example.com", "usageStatus": "ok"}],
    }
    fake = tmp_path / "cswap"
    fake.write_text(f"#!/bin/sh\necho '{json.dumps(payload)}'\n")
    fake.chmod(0o755)
    acc = accounts.read(str(fake))
    assert list(acc) == SNAPSHOT["accounts"] and list(acc["accounts"][0]) == SNAPSHOT["account"]
    # control characters in a title arrive stripped
    [q4] = doc["sections"]["owner"]
    assert q4["title"] == "title"
    assert q4["age"] == "0h50"  # crew_view.age_text, the one age format
    assert open_ends.clean("a\x1b[2Jb\x9bc\x00d") == "abcd"


def test_no_reader_has_a_writing_verb():
    """No reader names a board write, a log append or a cswap/gh verb that changes state."""
    banned = (
        "write_board",
        "append_",
        "record_transition",
        "enablePullRequestAutoMerge",
        "mutation",
        "cswap switch",
        '"switch"',
        "--token-status",
    )
    # the event poller and tail are writers by design: their own files under the crew's events
    # folder, the board only through `board.py news worker` (test_event_routes covers it)
    # `crew_wishes.py` moves a ticket on a companion's wish and logs it as `board.py move` does
    writers = ("event_poller.py", "event_tail.py", "crew_wishes.py")
    for path in HERE.glob("*.py"):
        if path.name.startswith("test_") or path.name in writers:
            continue
        text = path.read_text()
        for word in banned:
            assert word not in text, f"{path.name}: {word}"


# --- weside's board ---------------------------------------------------------------------------


def end(section, end_kind, item, minutes=10, title="from weside", **facts):
    base = {"section": section, "end_kind": end_kind, "item": item, "holder": "owner", "for": None}
    base.update(since=at(minutes), red=section == "red", title_withheld=title is None, **facts)
    key = f"{section}:{end_kind}:{item}"
    return {
        "kind": "open_end",
        "key": key,
        "source": "board",
        "facts": base,
        "text": {"title": title},
    }


def seat(key, name, doing="from weside", **facts):
    base = {"name": name, "role": "master", "state": "busy", "activity": "working", "keys": []}
    base.update(waiting_on=None, blocked_kind=None, since=at(30), said_at=at(30), started_by=None)
    item = {"kind": "session", "key": key, "source": "sessions", "text": {"doing": doing}}
    return {**item, "facts": {**base, **facts}}


@pytest.fixture
def seen(world):
    """The world in a repo that names circle 5, a running collector, and `put(...)`, which lays the
    carrier's file and returns the document."""
    (world["repo"] / ".weside" / "config.json").write_text('{"weside": {"circle_id": 5}}')
    folder = world["state"] / "crew"
    folder.mkdir()
    held = (folder / "collector.lock").open("w")
    fcntl.flock(held, fcntl.LOCK_EX)

    def put(items=(), changes=(), build=None, **more):
        board = {"owned_by": "here"}
        doc = {"schema_version": 1, "read_at": at(20 / 60), "reachable": True, "reason": None}
        doc.update(state={"board": board, "items": list(items)}, changes=list(changes))
        doc.update(more)
        (folder / "5.weside.json").write_text(json.dumps(doc))
        return zbuild(world, **(build or {}))

    yield {**world, "put": put, "lock": held, "file": folder / "5.weside.json"}
    held.close()


def test_rows_and_sessions_come_from_weside_and_a_local_one_is_marked(seen, monkeypatch):
    """The machine's value stands for weside's only where it is newer or weside has none, and says so."""
    mine = [
        {"name": name, "session_id": f"s-{name}", "said_at": at(minutes), "doing": "from here"}
        for name, minutes in (("older", 40), ("newer", 5), ("new", 1))
    ]
    entry = {**dict.fromkeys(zentrale.crew_view.FIELDS), "role": "master", "plugin": "9.1.0"}
    working = [{**entry, "keys": [], "waits": False, "age_s": 60, **m} for m in mine]
    monkeypatch.setattr(zentrale, "_sessions", lambda *_a: ([], working))
    doc = seen["put"](
        [
            end("owner", "question", "Q3", 90),
            end("owner", "question", "Q4", title=None),
            end("waiting", "session", "far", holder=None),
            seat("s-older", "older", waiting_on="s-newer", activity="waiting:role"),
            seat("s-newer", "newer"),
            seat("s-gone", "worker-1", role="worker", started_by="s-older", said_at=None),
        ]
    )
    weside = doc["weside"]
    assert (weside["from"], weside["ok"]) == ("weside", True)
    assert weside["line"] == "from weside · 20 s ago"
    owner = {r["item"]: r for r in doc["sections"]["owner"]}
    assert owner["Q3"]["title"] == "from weside" and owner["Q3"]["age"] == "1h30"
    # weside is sent no title of a security ticket: the machine's own stands in the row
    assert owner["Q4"]["title"] == "title" and "local" not in owner["Q4"]
    waiting = {r["item"]: r for r in doc["sections"]["waiting"]}
    assert waiting["far"]["holder"] == "no holder" and waiting["alpha-7"]["local"] is True
    assert [r["local"] for r in doc["sections"]["red"]] == [True]  # the PR weside has not got yet
    work = {e["name"]: (e["doing"], e.get("local", False)) for e in doc["sections"]["working"]}
    assert work == {
        "older": ("from weside", False),
        "newer": ("from here", True),
        "new": ("from here", True),
        "worker-1": ("from weside", False),
    }
    rows = {e["name"]: e for e in doc["sections"]["working"]}
    assert rows["older"]["waiting_on"] == "newer" and rows["older"]["plugin"] == "9.1.0"
    assert rows["worker-1"]["starter"] == rows["worker-1"]["group"] == "older"
    shown = zentrale.text(doc)
    assert shown.startswith("from weside · 20 s ago") and shown.count("this machine") == 5
    # `--fast` and `--local` never read the file
    for how in ({"fast": True}, {"local": True}):
        alone = seen["put"]([end("owner", "question", "Q3")], build=how)
        assert alone["weside"] is None
        assert [r["item"] for r in alone["sections"]["owner"]] == ["Q4"]


def test_no_control_character_of_weside_reaches_the_terminal(seen):
    bad = "a\x1b[2Jb\x9bc\x07d\x1b]0;x\n"
    doc = seen["put"]([end("owner", "question", "Q1", title=bad), seat("s", bad, bad)])
    drawn = json.dumps([doc["sections"], doc["weside"]], ensure_ascii=False)
    assert "abcd" in drawn and not zentrale.open_ends._CONTROL.search(drawn)
    assert "\\u001b" not in drawn and "\\n" not in drawn


def cut(code, **facts):
    return {"reachable": False, "read_at": at(12), "reason": {"code": code, **facts}}


HERE_LINE = "showing this machine only, 12:00 UTC"
HEARD = "last contact 12 min ago"
GONE = f"weside not reachable · {HERE_LINE} · "
APART = f"not in sync with weside · {HERE_LINE}"


@pytest.mark.parametrize(
    "more, line, detail",
    [
        (cut("network"), f"{GONE}{HEARD} · no network", None),
        (cut("server"), f"{GONE}{HEARD} · server error", None),
        ({**cut("no_answer"), "read_at": None}, f"{GONE}no contact yet · no answer", None),
        (
            cut("login", text="E401 \x1b[2J"),
            f"{APART} · {HEARD}",
            "sign-in rejected · run `weside auth login`",
        ),
        (
            cut("second_factor"),
            f"{APART} · {HEARD}",
            "your account uses a second factor · the weside CLI doesn't support it yet",
        ),
        (
            cut("other_account"),
            f"{APART} · {HEARD}",
            "another weside account is signed in · see `weside crew service status`",
        ),
        (
            cut("no_circle"),
            f"{APART} · {HEARD}",
            "circle not found · check `weside.circle_id` in .weside/config.json",
        ),
        (
            cut("other_machine", moved_at=at(90)),
            f"{APART} · {HEARD}",
            "board moved to another machine, 10:30 UTC · `weside crew move` brings it back",
        ),
        (
            cut("other_machine", moved_at=at(24 * 60)),
            f"{APART} · {HEARD}",
            "board moved to another machine, 31 Mar · `weside crew move` brings it back",
        ),
        (
            cut("other_machine", moved_at=None),
            f"{APART} · {HEARD}",
            "board moved to another machine · `weside crew move` brings it back",
        ),
        (
            cut("no_document"),
            f"{APART} · {HEARD} · nothing to send for this circle yet",
            None,
        ),
        (
            cut("version", found=2, known=1),
            f"{APART} · {HEARD}",
            "weside CLI is too old · update it",
        ),
        (cut("version", found=1, known=2), f"{APART} · {HEARD}", "plugin is too old · update it"),
        (
            {"reason": {"code": "refused", "text": "422"}},  # weside answers, and takes nothing
            f"{APART} · last contact 20 s ago · weside rejected the data, see log",
            None,
        ),
        (cut("E_NEW", text="Traceback"), f"{APART} · {HEARD}", None),
        (cut(["network"]), f"{APART} · {HEARD}", None),
        (
            {"read_at": at(3)},
            f"{APART} · last contact 3 min ago",
            "sync isn't running · `weside crew service status` says why",
        ),
        ({"schema_version": 2}, APART, "plugin is too old · update it"),
        ({"schema_version": 0}, APART, "weside CLI is too old · update it"),
        (
            {"state": {"board": {}, "items": ["x"]}},
            f"{APART} · can't read the data from weside",
            None,
        ),
    ],
)
def test_out_of_contact_the_machine_is_shown_with_the_reason(seen, more, line, detail):
    got = seen["put"]([end("owner", "question", "Q9")], **more)
    assert got["weside"] == {"from": "machine", "ok": False, "line": line, "detail": detail}
    assert len(f"  {detail or ''}") <= 80  # the pane's second line, unclipped at 80 columns
    assert [r["item"] for r in got["sections"]["owner"]] == ["Q4"]
    assert "local" not in got["sections"]["owner"][0]


def test_the_processes_that_are_missing(seen):
    """No file yet, no collector, and neither: a machine that takes no part sees what it saw."""
    waits = zbuild(seen)["weside"]
    assert waits["line"] == f"{APART} · no contact yet"
    assert waits["detail"] == "sync isn't running · `weside crew service status` says why"
    fcntl.flock(seen["lock"], fcntl.LOCK_UN)
    assert zbuild(seen)["weside"] is None
    dead = seen["put"]([end("owner", "question", "Q9")])
    assert dead["weside"]["line"] == f"this machine sends nothing new to weside · {HERE_LINE}"
    assert dead["weside"]["detail"] == "collector isn't running"
    assert [r["item"] for r in dead["sections"]["owner"]] == ["Q4"]
    # without a document either: the collector is what is missing
    gone = {"reachable": False, "reason": {"code": "no_document", "text": "x"}}
    assert seen["put"](**gone)["weside"] == dead["weside"]
    (seen["repo"] / ".weside" / "config.json").unlink()
    assert seen["put"]()["weside"] is None


def test_a_circle_without_a_board_is_no_fault(seen):
    assert seen["put"](state={"board": None, "items": []})["weside"] == {
        "from": "machine",
        "ok": True,
        "line": "weside has no board for this circle yet · showing this machine only, 12:00 UTC",
        "detail": None,
    }
    # nor is the time before the first contact, while there is no document to send
    waits = {"reachable": False, "read_at": None, "reason": {"code": "no_document", "text": "x"}}
    assert seen["put"](**waits)["weside"] == {
        "from": "machine",
        "ok": True,
        "line": "first sync with weside pending · showing this machine only, 12:00 UTC",
        "detail": None,
    }


def test_lanes_come_from_the_changes_and_a_silence_is_a_gap(seen):
    def change(key, hours, before, after, op="changed", **more):
        row = {"kind": "session", "key": key, "op": op, "before": before, "after": after}
        return {**row, "written_at": at(60 * hours), "logged_at": at(0), **more}

    def was(name, activity, on=None):
        return {"name": name, "activity": activity, "waiting_on": on}

    silent = {"silent_from": at(180), "silent_until": at(120)}
    changes = [
        change("s-a", 10, was("a", "working"), was("a", "waiting:role", "s-b")),
        change("s-c", 8, None, was("c", "idle"), "added"),
        change("s-a", 6, was("a", "waiting:role", "s-b"), was("a", "working")),
        change("s-a", 5, was("a", "working"), {**was("a", "working"), "keys": ["K-1"]}),
        change("s-c", 4, was("c", "idle"), None, "removed"),
        {"kind": "carrier", "key": "carrier", "op": "changed", "before": None, "after": silent},
    ]
    state = [
        seat("s-a", "a"),
        seat("s-b", "b", activity=None),
        seat("s-d", "d", activity="parked"),
    ]
    shown = seen["put"](state, changes)["weside"]
    lanes = shown["lanes"]
    assert shown["gaps"] == [{"start": at(180), "end": at(120)}]
    assert shown["running"] == ["a", "b", "d"]
    got = {(i["who"], i["kind"], i["start"], i["end"]) for i in lanes}
    begin, now = at(24 * 60), at(0)
    assert got == {
        ("a", "working", begin, at(600)),
        ("a", "waiting:b", at(600), at(360)),
        ("a", "working", at(360), at(180)),
        ("a", "working", at(120), now),
        ("c", "idle", at(480), at(240)),
        ("d", "parked", begin, at(180)),
        ("d", "parked", at(120), now),
    }
    assert weside_view.lanes({}, [], UNTIL, []) == {"lanes": [], "gaps": [], "running": []}


# The cases every reader of weside's log has to draw alike: a copy of the file the app's backend
# tests its strips with. Whoever changes one copy changes the other.
SHARED = json.loads((HERE / "fixtures" / "crew_lanes_case.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", SHARED["cases"], ids=lambda case: case["name"])
def test_the_case_shared_with_the_app(case):
    iso = open_ends.iso
    gaps, lanes = weside_view.strips(
        case["state"],
        case["changes"],
        weside_view.fi.parse_ts(SHARED["now"]),
        log_begins=case["log_begins_with_the_first_change"],
        hours=SHARED["hours"],
    )
    assert [{"from": iso(a), "until": iso(b)} for a, b in gaps] == case["gaps"], case["says"]
    names = ("activity", "waiting_on", "from", "until")
    assert [
        {
            "key": key,
            "runs": lane["runs"],
            "stretches": [
                dict(zip(names, (k, on, iso(a), iso(b)))) for k, on, a, b in lane["stretches"]
            ],
        }
        for key, lane in lanes.items()
    ] == case["lanes"], case["says"]


def read(folder, collected, every_s=60):
    path = folder / "5.json"
    sources = {"sessions": {"collected_at": collected, "every_s": every_s}}
    path.write_text(json.dumps({"sources": sources}))
    return path


@pytest.mark.parametrize(
    "read_at, collected, since",
    [
        (at(1), at(1), []),
        (at(1), at(10), [at(10)]),  # the collector stands
        (at(10), at(1), [at(10)]),  # the carrier stands: rows are missing
        (at(4), at(5), [at(4), at(5)]),  # the earlier one begins the gap
        (at(3), at(3), []),  # each only past its own limit
    ],
)
def test_an_ongoing_silence_has_two_sources(tmp_path, read_at, collected, since):
    spans, unknown = weside_view.live_silences(read_at, read(tmp_path, collected), UNTIL)
    assert [weside_view.open_ends.iso(a) for a, _ in spans] == since and unknown is None


@pytest.mark.parametrize("read_at, collected", [(None, at(1)), ("soon", at(1)), (at(1), None)])
def test_a_missing_time_invents_no_gap_and_says_so(tmp_path, read_at, collected):
    spans, unknown = weside_view.live_silences(read_at, read(tmp_path, collected), UNTIL)
    assert spans == [] and unknown.startswith("gap not known")
    assert weside_view.live_silences(at(1), tmp_path / "none.json", UNTIL)[1]


def test_a_quiet_board_has_no_gap(seen):
    """`heard_at` and the ages in the carrier's file are as old as its last new log row."""
    read(seen["state"] / "crew", at(1))
    old = {"collected_at": at(600), "every_s": 60, "age": 36000, "silent": True}
    state = {
        "board": {"heard_at": at(600)},
        "sources": {"sessions": old},
        "items": [seat("s-a", "a")],
    }
    shown = seen["put"](state=state)["weside"]
    assert shown["gaps"] == [] and shown["gaps_unknown"] is None
    assert [i["kind"] for i in shown["lanes"]] == ["working"]
    read(seen["state"] / "crew", at(10))
    shown = seen["put"](state=state)["weside"]
    assert shown["gaps"] == [{"start": at(10), "end": at(0)}]


def test_every_reason_of_the_contract_has_its_words():
    """board.md's table is what the carrier is built against."""
    contract = (HERE.parents[1] / "docs" / "board.md").read_text(encoding="utf-8")
    table = contract.split("| Code | When |")[1].split("\n\n")[0]
    assert set(re.findall(r"^\s*\| `(\w+)` \|", table, re.M)) == {
        *weside_view.AT_THE_END,
        *weside_view.OWN_LINE,
    }


def test_another_time_or_another_board_is_the_machines_own(seen, monkeypatch, capsys):
    """weside knows the crew's own board, and it knows it now."""
    seen["put"]([end("owner", "question", "Q3")])
    own, other = seen["state"] / "board.json", seen["state"] / "other.json"
    other.write_text(own.read_text())
    assert zbuild(seen, board=str(own))["weside"]["from"] == "weside"
    assert zbuild(seen, board=str(other))["weside"] is None
    asked = []
    monkeypatch.setattr(zentrale, "build", lambda **kw: asked.append(kw["local"]) or {})
    zentrale.main(["--json", "--until", "2026-04-01T12:00:00Z"])
    zentrale.main(["--json"])
    assert asked == [True, False]


def of_companion(kind, row_key, text=None, minutes=5, **facts):
    facts = {"companion_id": 7, "companion_name": "Ada", **facts}
    row = {"kind": kind, "key": row_key, "origin": "weside", "written_at": at(minutes)}
    return {**row, "facts": facts, "text": text}


def asked(ask, **facts):
    base = {"question_id": "W12", "state": "open", "key": "ABC-7", "asked_at": at(30)}
    text = {"ask": ask, "recommendation": "the left one", "key_title": None}
    return of_companion("question", "weside:q", text, **{**base, **facts})


def test_what_a_companion_entered_stands_on_the_terminal_board(seen):
    """Red arm: a session's text and its line breaks, joined or with an escape in it."""
    note = {"text": "Look at the \x1b[2Jhinge.\nThen the door."}
    doc = seen["put"](
        [
            asked("Which door?\nAnd why?"),
            of_companion("note", "n", note, target_kind="work_item", target_key="ABC-7"),
        ]
    )
    shown = zentrale.text(doc).splitlines()
    owner = shown.index("With the owner:")
    assert shown[owner + 1].startswith("  W12 · Ada, from weside · ")
    assert shown[owner + 2 : owner + 5] == [
        "    Which door?",
        "    And why?",
        "    → the left one",
    ]
    entries = shown.index("From weside:")
    assert shown[entries + 1].startswith("  ABC-7 · Note from Ada · ")
    assert shown[entries + 2 : entries + 4] == ["    Look at the hinge.", "    Then the door."]
    assert "\x1b" not in json.dumps(doc, ensure_ascii=False)


@pytest.mark.parametrize("state", ["open", "answered"])
def test_a_refusal_hours_after_the_press_stands_on_the_board(seen, state):
    """Red arm: the outcome came while no pane was open, and weside is not reachable now."""
    folder = seen["state"] / "crew" / "5.answers"
    folder.mkdir()
    end = {"outcome": "changed", "reason": None, "answered_from": None, "at": at(300)}
    end.update(question_key="weside:q", question_id="W12", companion_name="Ada")
    (folder / "0b7e6f3c-9a52-4d0e-8f4e-2a1f3f0f7a11.outcome.json").write_text(json.dumps(end))
    offline = {"reachable": False, "reason": {"code": "network"}}
    doc = seen["put"]([asked("The new words?", state=state)], **offline)
    shown = [line.strip() for line in zentrale.text(doc).splitlines()]
    sentence = (
        "W12: your answer doesn't count yet, Ada has added to the question. "
        "Read it again, then answer."
    )
    assert doc["weside"]["from"] == "machine"
    if state == "open":  # the question's own line names the number
        sentence = sentence.replace("W12: your", "Your")
    after = shown[shown.index(sentence) + 1]
    assert (after == "The new words?") is (state == "open")


def wished(detail=None, result="refused", **more):
    """A work item as weside's board gives it, with the last wish for it."""
    wish = {"entry_id": "e", "act": "select", "from_state": "backlog", "delivery": "received"}
    wish.update(author={"through": "Ada"}, result=result, detail=detail, detail_state=None)
    wish.update(created_at=at(60), expires_at=at(-60), result_at=at(300), seen_at=None)
    row = {"kind": "work_item", "key": "ABC-7", "origin": "machine", "written_at": at(5)}
    facts = {"state": "backlog", "title_withheld": more.pop("withheld", False)}
    return {**row, "facts": facts, "text": {"title": "A hinge"}, "wish": {**wish, **more}}


def test_a_refused_wish_nobody_has_seen_lies_with_the_owner_after_the_questions(seen):
    """Red arm: a wish that came to nothing shows in the app alone."""
    odd = {"through": "Ada\x1b[2J\nQ9: denied"}
    doc = seen["put"]([wished("plan_missing", author=odd), asked("Which door?")])
    shown = zentrale.text(doc).splitlines()
    lines = shown[shown.index("With the owner:") + 1 :]
    at_wish = next(n for n, line in enumerate(lines) if line.startswith("  ABC-7 · Ada"))
    assert lines[0].startswith("  W12 · ") and at_wish > 2
    assert "'s wish: Backlog → Ready · " in lines[at_wish] and "A hinge" in lines[at_wish]
    assert lines[at_wish + 1] == "    Declined: the plan is still missing."
    assert "\x1b" not in json.dumps(doc, ensure_ascii=False)


@pytest.mark.parametrize(
    ("item", "sentence"),
    [
        (
            wished("moved_meanwhile", detail_state="in_progress"),
            'Declined: it is now "In progress".',
        ),
        (wished("a_later_reason"), "Declined."),
        (
            wished(result="expired"),
            "Expired: the computer couldn't carry out the request for 7 days.",
        ),
        (wished(result="done"), None),
        (wished(result="unknown"), None),
        (wished(result=None), None),
        (wished("plan_missing", seen_at=at(1)), None),
    ],
)
def test_which_wishes_lie_with_the_owner(seen, item, sentence):
    owner = [line["text"] for line in seen["put"]([item])["companions"]["owner"]]
    assert owner[1:] == ([sentence] if sentence else [])


def test_a_withheld_title_stays_withheld_at_a_wish(seen):
    doc = seen["put"]([wished("plan_missing", withheld=True)])
    assert "A hinge" not in json.dumps(doc["companions"])


def test_every_reason_of_a_refusal_has_its_sentence():
    """board.md's table is what weside takes from the machine."""
    contract = (HERE.parents[1] / "docs" / "board.md").read_text(encoding="utf-8")
    table = contract.split("| `detail` of a refused wish |")[1].split("\n\n")[0]
    listed = set(re.findall(r"^\| `(\w+)` \|", table, re.M))
    assert listed == {*crew_terminal_answers.DECLINED, "moved_meanwhile"}
    from_rules = set(boardlib.REFUSALS.values())
    assert from_rules < listed


def test_the_companions_entries_come_with_the_fast_read_and_only_for_the_own_board(seen):
    seen["put"]([asked("Which door?")])
    assert zbuild(seen, fast=True)["companions"]["questions"][0]["id"] == "W12"
    assert zbuild(seen, local=True)["companions"] is None
    other = seen["state"] / "other.json"
    other.write_text((seen["state"] / "board.json").read_text())
    assert zbuild(seen, board=str(other))["companions"] is None
