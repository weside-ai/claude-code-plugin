"""ticket_snapshot.py: the one atomic write, its fields, no other write path, stale and missing."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import ticket_snapshot as ts  # noqa: E402
from test_open_ends import CREW, UNTIL, at, build, jsonl, make_board  # noqa: E402

SCRIPT = HERE / "ticket_snapshot.py"
MINIMAL = {
    "version": 2,
    "roles": {"coordinator": "coord"},
    "members": {"coord": {"name": "Coord"}},
}
SEARCH = {
    "issues": [
        {
            "key": "ABC-15",
            "fields": {
                "status": {"name": "In Progress"},
                "summary": "x",
                "parent": {"key": "ABC-1"},
                "components": [{"name": "Platform"}],
                "labels": ["backend", "owner-ada"],
                "priority": {"name": "High"},
                "updated": "2026-11-21T10:00:00.000+0100",  # Jira's offset form
                "issuetype": {"name": "Story"},
            },
        },
        {"key": "ABC-16", "fields": {"status": {"name": "Selected for Development"}}},
        {
            "key": "ABC-1",
            "fields": {"status": {"name": "In Progress"}, "issuetype": {"name": "Epic"}},
        },
    ]
}


FILES = ["board-tickets.json", "board-tickets.lock"]


def run_write(board: Path, stdin: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "write", "--board", str(board)],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def test_record_keeps_fix_version_names():
    rec = ts._record(
        {
            "key": "A-1",
            "fields": {
                "status": {"name": "Backlog"},
                "fixVersions": [{"name": "Wave 2"}, {"id": "9"}],
            },
        }
    )
    assert rec == {"status": "Backlog", "versions": ["Wave 2"]}
    assert "versions" not in ts._record({"key": "A-1", "fields": {"status": {"name": "Backlog"}}})


def test_record_keeps_the_labels_or_says_nothing():
    def of(**fields):
        return ts._record({"key": "A-1", "fields": {"status": {"name": "x"}, **fields}})

    assert of(labels=["backend", "Security"])["labels"] == ["backend", "Security"]
    assert of(labels=[])["labels"] == [] and "labels" not in of()


def test_record_keeps_a_due_date_or_says_nothing():
    def of(**fields):
        return ts._record({"key": "A-1", "fields": {"status": {"name": "x"}, **fields}})

    assert of(duedate="2026-02-28")["due"] == "2026-02-28"
    for unread in (None, "", "2026-02-30", "soon", "20260228", "2026-02-28T00:00:00Z", 7, ["x"]):
        assert of(duedate=unread) == {"status": "x"}, unread
    assert of() == {"status": "x"}


def test_write_is_atomic_with_its_fields(tmp_path, monkeypatch):
    board = tmp_path / "board.json"
    out = run_write(board, json.dumps(SEARCH))
    assert out.returncode == 0, out.stderr
    target = tmp_path / "board-tickets.json"
    assert out.stdout.strip() == str(target)
    doc = json.loads(target.read_text())
    assert list(doc) == ["schema_version", "@taken", "stories", "epics"]  # the field snapshot
    assert doc["schema_version"] == 2
    assert doc["stories"] == {
        "ABC-15": {
            "status": "In Progress",
            "summary": "x",
            "epic": "ABC-1",
            "components": ["Platform"],
            "owners": ["owner-ada"],
            "labels": ["backend", "owner-ada"],
            "priority": "High",
            "updated": "2026-11-21T09:00:00Z",
        },
        "ABC-16": {"status": "Selected for Development"},
    }
    assert doc["epics"] == {"ABC-1": {"status": "In Progress"}}  # an epic is no story
    # the readers: records for the new fields, key → status of the stories for the old ones
    taken = ts.fi.parse_ts(doc["@taken"])
    stories, epics, _line, fresh = ts.read_records(target, taken, 45)
    assert (stories, epics, fresh) == (doc["stories"], doc["epics"], True)
    assert ts.read(target, taken, 45)[0] == {
        "ABC-15": "In Progress",
        "ABC-16": "Selected for Development",
    }
    assert sorted(p.name for p in tmp_path.iterdir()) == FILES  # no temp left
    # the write goes through os.replace from a temp file in the same folder
    seen = []
    real = os.replace
    monkeypatch.setattr(
        ts.os, "replace", lambda a, b: seen.append((Path(a).parent, b)) or real(a, b)
    )
    ts.write(board, {"ABC-1": {"status": "Done"}}, UNTIL)
    assert seen == [(tmp_path, target)]
    # a failing replace leaves the old file whole and no temp behind
    monkeypatch.setattr(ts.os, "replace", lambda *_a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        ts.write(board, {"ABC-2": {"status": "Done"}}, UNTIL)
    assert json.loads(target.read_text())["stories"]["ABC-1"] == {"status": "Done"}
    assert sorted(p.name for p in tmp_path.iterdir()) == FILES


@pytest.mark.parametrize("stdin", ["[1]", '{"ABC-1": 3}', '"text"', "not json"])
def test_a_strange_answer_writes_nothing(tmp_path, stdin):
    out = run_write(tmp_path / "board.json", stdin)
    assert list(tmp_path.iterdir()) == []
    assert out.returncode == 2 and "refused, nothing written" in out.stderr, out.stderr


def test_no_other_write_path():
    """One write in the module (`_put`: mkstemp, fdopen, os.replace); no ticket system call."""
    tree = ast.parse(SCRIPT.read_text())
    writers = {
        "write_text",
        "write_bytes",
        "open",
        "replace",
        "rename",
        "mkstemp",
        "fdopen",
        "unlink",
    }
    found = {}
    for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        for call in [c for c in ast.walk(fn) if isinstance(c, ast.Call)]:
            name = getattr(call.func, "attr", getattr(call.func, "id", None))
            if name in writers:
                found.setdefault(fn.name, set()).add(name)
    assert found == {
        "_put": {"mkstemp", "fdopen", "replace", "unlink"},
        "_locked": {"open"},
    }
    text = SCRIPT.read_text()
    for word in ("subprocess", "urllib", "http", "requests", "socket"):
        assert f"import {word}" not in text


# --- one ticket, read alone ------------------------------------------------------------------------


def found(status, updated=60, **more):
    """A ticket as the ticketing system answers; `updated`: so many minutes ago."""
    fields = {"status": {"name": status}, "summary": "a story", "updated": at(updated), **more}
    return {"key": "ABC-1", "fields": {**fields, "parent": {"key": "ABC-9"}}}


def where(board) -> dict:
    """Section → the status `ABC-1` has there."""
    doc = json.loads(ts.path_for(board).read_text())
    sections = {name: doc.get(name) or {} for name in ts.SECTIONS}
    return {name: s["ABC-1"]["status"] for name, s in sections.items() if "ABC-1" in s}


def lay(board, minutes=30, **sections):
    now = UNTIL - timedelta(minutes=minutes)
    parts = {"stories": {}, "epics": {}, "parked": None, **sections}
    ts.write(board, parts.pop("stories"), now, begun=now, **parts)


OLD = {"status": "In Progress", "updated": at(60)}


def test_one_ticket_goes_where_its_state_belongs(tmp_path):
    board = make_board(tmp_path)
    lay(board, stories={"ABC-1": OLD, "ABC-2": OLD}, parked={"ABC-3": {"status": "On Hold"}})
    before = json.loads(ts.path_for(board).read_text())
    ts.write_one(board, found("On Hold", 1), UNTIL, parked=True)
    assert where(board) == {"board": "On Hold"}
    ts.write_one(board, found("Backlog", 0), UNTIL, parked=False)
    assert where(board) == {"stories": "Backlog"}
    doc = json.loads(ts.path_for(board).read_text())
    assert doc["stories"]["ABC-1"]["epic"] == "ABC-9"
    assert doc["@taken"] == before["@taken"]  # it says how old all the others are
    assert (doc["stories"]["ABC-2"], doc["board"]["ABC-3"]) == (
        before["stories"]["ABC-2"],
        before["board"]["ABC-3"],
    )


def test_a_parked_ticket_stays_in_sight_without_a_section_for_it(tmp_path):
    board = make_board(tmp_path)
    lay(board, stories={"ABC-1": OLD})
    ts.write_one(board, found("On Hold", 1), UNTIL, parked=True)
    assert where(board) == {"stories": "On Hold"}
    assert "board" not in json.loads(ts.path_for(board).read_text())


def test_an_epic_stays_one(tmp_path):
    board = make_board(tmp_path)
    lay(board, epics={"ABC-1": OLD}, parked={})
    kind = {"issuetype": {"name": "Epic"}}
    ts.write_one(board, found("Backlog", 1, **kind), UNTIL, parked=False)
    assert where(board) == {"epics": "Backlog"}
    ts.write_one(board, found("On Hold", 0, **kind), UNTIL, parked=True)
    doc = json.loads(ts.path_for(board).read_text())
    assert where(board) == {"board": "On Hold"} and doc["board"]["ABC-1"]["is_epic"] is True


def test_without_a_snapshot_one_ticket_makes_none(tmp_path):
    ts.write_one(tmp_path / "board.json", found("Backlog"), UNTIL, parked=False)
    assert not ts.path_for(tmp_path / "board.json").exists()


@pytest.mark.parametrize(
    ("begun", "updated", "kept"),
    [
        (-60, 60, True),  # the fetch began before the ticket was read
        (0, 60, True),
        (5, 60, True),  # after it, from an index that does not know the change yet
        (5, 0, False),  # after it, and it knows the change
        (600, 0, False),
    ],
)
@pytest.mark.parametrize("section", ["stories", "board", None])
def test_a_snapshot_fetched_meanwhile_does_not_put_the_ticket_back(
    tmp_path, begun, updated, kept, section
):
    board = make_board(tmp_path)
    lay(board, stories={"ABC-1": OLD}, parked={})
    ts.write_one(board, found("On Hold", 1), UNTIL, parked=True)
    old = {"ABC-1": {"status": "In Progress", "updated": at(updated)}}
    ts.write(
        board,
        old if section == "stories" else {},
        UNTIL + timedelta(seconds=700),
        {},
        old if section == "board" else {},
        begun=UNTIL + timedelta(seconds=begun),
    )
    if section is None:  # no answer names it: only when the fetch began counts
        kept = begun <= 0
    other = {} if section is None else {section: "In Progress"}
    assert where(board) == ({"board": "On Hold"} if kept else other)


def test_a_kept_parked_ticket_makes_no_section_that_was_not_fetched(tmp_path):
    """A section with one ticket would say that all others are gone."""
    board = make_board(tmp_path)
    lay(board, stories={"ABC-1": OLD}, parked={})
    ts.write_one(board, found("On Hold", 1), UNTIL, parked=True)
    ts.write(board, {}, UNTIL, {}, None, begun=UNTIL - timedelta(minutes=1))
    assert where(board) == {"stories": "On Hold"}
    assert "board" not in json.loads(ts.path_for(board).read_text())


def test_a_kept_ticket_survives_two_slow_fetches_and_not_a_later_one(tmp_path):
    board = make_board(tmp_path)
    lay(board, stories={"ABC-1": OLD}, parked={})
    ts.write_one(board, found("On Hold", 1), UNTIL, parked=True)
    for begun in (-60, -30):
        ts.write(board, {"ABC-1": OLD}, UNTIL, {}, {}, begun=UNTIL + timedelta(seconds=begun))
        assert where(board) == {"board": "On Hold"}
    new = {"status": "Done", "updated": at(0)}
    ts.write(board, {"ABC-1": new}, UNTIL, {}, {}, begun=UNTIL + timedelta(seconds=30))
    assert where(board) == {"stories": "Done"}


def test_a_session_that_reads_and_writes_later_does_not_put_it_back(tmp_path):
    """The command line does not know when its answer was read: some minutes ago, it takes."""
    board = make_board(tmp_path)
    lay(board, stories={"ABC-1": OLD}, parked={})
    now = datetime.now(timezone.utc)
    ts.write_one(board, found("On Hold", 1), now - timedelta(minutes=5), parked=True)
    assert run_write(board, json.dumps({"ABC-1": "In Progress"})).returncode == 0
    assert where(board) == {"stories": "On Hold"}


def test_stale_and_missing(tmp_path):
    board = make_board(tmp_path)
    jsonl(tmp_path / "board-transitions.jsonl", [])
    target = ts.path_for(board)
    assert "tickets: not read (no snapshot)" in build(board)["gaps"]
    ts.write(board, {"ABC-15": {"status": "In Progress"}}, UNTIL - timedelta(minutes=44))
    fresh = build(board)
    assert "ABC-15" in {r["item"] for r in fresh["rows"]}
    assert not [g for g in fresh["gaps"] if g.startswith("tickets")]
    ts.write(board, {"ABC-15": {"status": "In Progress"}}, UNTIL - timedelta(minutes=46))
    stale = build(board)
    assert f"tickets: stale since {at(46)}" in stale["gaps"]
    assert "ABC-15" not in {r["item"] for r in stale["rows"]}
    assert CREW["flow"]["tickets_stale_min"] == 45
    doc = json.loads(target.read_text())
    target.write_text(json.dumps({k: v for k, v in doc.items() if k != "@taken"}))
    assert "tickets: stale since unknown (no @taken)" in build(board)["gaps"]  # never current
    target.write_text(json.dumps({"schema_version": 1, "@taken": at(1), "ABC-15": "In Progress"}))
    assert "tickets: not read (schema_version 1)" in build(board)["gaps"]


@pytest.mark.parametrize(
    ("flow", "ok"), [({"tickets_stale_min": 60}, True), ({"tickets_stale": 60}, False)]
)
def test_tickets_stale_min_key_strict(tmp_path, flow, ok):
    (tmp_path / ".weside").mkdir()
    (tmp_path / ".weside" / "crew.json").write_text(json.dumps({**MINIMAL, "flow": flow}))
    out = subprocess.run(
        [
            sys.executable,
            str(HERE.parent / "crew.py"),
            "validate",
            "--strict",
            "--from",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (out.returncode == 0) is ok, out.stderr
