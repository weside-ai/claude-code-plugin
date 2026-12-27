"""crew_answers.py: what an entry from weside may do on this machine, and which result it leaves."""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import crew_answers as ca  # noqa: E402
from test_crew_document import entry  # noqa: E402

MACHINE = "machine-0001"
ASKED, MOVED = "a" * 40, "b" * 40
SECRET = "do it with s3cret-w0rd"
MERGE = {"cause": "merge-go", "pr_url": "https://github.com/acme/app/pull/5", "one_way": "money"}


class World:
    def __init__(self, tmp: Path):
        self.board, self.now = tmp / "board.json", 0.0
        self.entries = tmp / "crew" / "5.entries"
        self.entries.mkdir(parents=True)
        self.lines: list = []
        self.pr = ("OPEN", ASKED)  # None: gh fails
        self.comments: list = []  # (body, whether it is posted)
        self.posts = True
        self.applier = ca.Applier(tmp / "crew", self.lines.append, self.gh, lambda: self.now)
        self.queue: list = []

    def gh(self, argv, **kw):
        if argv[2] == "comment":
            self.comments.append(kw["input"])
            return subprocess.CompletedProcess(argv, 0 if self.posts else 1, "", "no net")
        if self.pr is None:
            return subprocess.CompletedProcess(argv, 1, "", "no net")
        out = json.dumps({"state": self.pr[0], "headRefOid": self.pr[1]})
        return subprocess.CompletedProcess(argv, 0, out, "")

    def ask(self, qid, uid, **more):
        row = {"id": qid, "session": "Ada", "ask": "Which?", "since": "2026-01-01T09:00Z", **more}
        self.queue.append(row)
        self.board.write_text(json.dumps({"owner_queue": self.queue}))
        with (self.board.parent / "board-questions.jsonl").open("a") as fh:
            fh.write(json.dumps({**row, "uid": uid, "outcome": "posted", "ts": "x"}) + "\n")

    def lay(self, key, folder=None, **more) -> Path:
        eid = str(uuid.uuid4())
        file = (folder or self.entries) / f"{eid}.json"
        file.parent.mkdir(exist_ok=True)
        file.write_text(json.dumps({**entry(key, eid, MACHINE), **more}))
        return file

    def turn(self, seconds=0):
        self.now += seconds
        self.applier.turn(self.board)

    def answers(self) -> list:
        path = self.board.parent / "board-answers.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def result(file: Path):
    path = file.with_name(f"{file.stem}.result.json")
    if not path.exists():
        return None
    got = json.loads(path.read_text())
    assert set(got) == {"result", "at", "detail"} and path.stat().st_mode & 0o777 == 0o600
    return got["result"], got["detail"]


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(ca.cd, "document_id", lambda: MACHINE)
    w = World(tmp_path)
    w.ask("Q1", "u1")
    w.ask("Q7", "u7", head=ASKED, **MERGE)
    return w


@pytest.mark.parametrize("answer", ["accept", "deny", "followup", "update"])
def test_an_entry_works_once_also_after_a_crash_before_its_result(world, answer):
    file = world.lay("u1", answer=answer, text="why\x1b[31m not\x07")
    world.turn()
    assert result(file) == ("applied", None)
    file.with_name(f"{file.stem}.result.json").unlink()
    world.turn()
    assert result(file) == ("applied", None)
    [line] = world.answers()
    assert (line["id"], line["answer"], line["via"]) == ("Q1", answer, "weside")
    assert (line["entry_id"], line["quote"]) == (file.stem, "why not")


def test_an_answer_a_day_old_counts_from_now(world):
    file = world.lay("u7", created_at="2026-01-01T10:00:00Z")
    world.turn()
    assert result(file) == ("applied", None)
    [line] = world.answers()
    age = datetime.now(timezone.utc) - datetime.fromisoformat(line["ts"].replace("Z", "+00:00"))
    assert age < timedelta(minutes=5) and line["answered_at"] == "2026-01-01T10:00:00Z"
    assert line["head"] == ASKED


@pytest.mark.parametrize(
    ("pr", "want", "line"),
    [
        (("OPEN", MOVED), ("stale_head", None), "stale_head"),
        (("MERGED", MOVED), ("applied", "already_merged"), "pr_merged"),
    ],
)
def test_a_yes_on_a_changed_change_request(world, pr, want, line):
    world.pr = pr
    file = world.lay("u7")
    world.turn()
    assert result(file) == want and [a["answer"] for a in world.answers()] == [line]


def test_a_head_nobody_can_read_makes_the_answer_wait_a_minute(world):
    world.pr = None
    file, other = world.lay("u7"), world.lay("u1")
    world.turn()
    assert result(file) is None and result(other) == ("applied", None)
    world.pr = ("OPEN", ASKED)
    world.turn(59)
    assert result(file) is None
    world.turn(1)
    assert result(file) == ("applied", None)


def test_applied_waits_for_the_go_comment(world):
    world.ask("Q8", "u8", head=ASKED, codex_finding="#3 a race", codex_reason="no", **MERGE)
    world.posts, file = False, world.lay("u8")
    for seconds in (0, 60, 60, 60, 60):  # tried at 0, 60 and 180
        world.turn(seconds)
    assert result(file) is None and len(world.comments) == 3
    world.posts = True
    world.turn(3600)
    assert result(file) == ("applied", None)
    assert len(world.answers()) == 1 and "in weside" in world.comments[-1]


def test_a_go_comment_that_never_posts_ends_after_an_hour(world):
    """The answer took effect long ago: a removed change request must not hide that for good."""
    world.ask("Q8", "u8", head=ASKED, codex_finding="#3 a race", codex_reason="no", **MERGE)
    world.posts, file = False, world.lay("u8")
    for _ in range(62):
        world.turn(60)
    assert result(file) is None
    for _ in range(3 * 60):
        world.turn(60)
    assert result(file) == ("applied", None) and len(world.comments) == ca.GO_TRIES
    assert "go comment" in world.lines[-1]


@pytest.mark.parametrize("answer", ["accept", "followup", "update"])
def test_the_terminal_was_first(world, answer):
    ca.answerlib.apply(ca.boardlib.StateDir(world.board), "Q1", "deny", "Ada")
    file = world.lay("u1", answer=answer)
    world.turn()
    assert result(file) == ("superseded", None)
    assert [a["answer"] for a in world.answers()] == ["deny"]


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"kind": "command"}, "kind 'command'"),
        ({"shell": SECRET}, "field 'shell'"),
        ({"answer": "withdraw"}, "field answer"),
        ({"answer": ["accept"]}, "field answer"),
        ({"answered_from": "mail"}, "field answered_from"),
        ({"text": SECRET + "x" * 4000}, "field text"),
        ({"text": {"a": SECRET}}, "field text"),
        ({"target": None}, "field target"),
        ({"target": {"kind": "session", "key": "u1"}}, "field target"),
        ({"target": {"kind": "question", "key": "u1", "id": "Q1"}}, "field target"),
        ({"created_at": "soon"}, "field created_at"),
        ({"expires_at": "2027-01-01T00:00:00Z"}, "field expires_at"),
        ({"entry_id": "another"}, "field entry_id"),
        ({"target": {"kind": "question", "key": "Q1"}}, "question is not known"),  # its number
    ],
)
def test_what_is_no_answer_changes_nothing(world, change, said):
    bad, good = world.lay("u1", **change), world.lay("u7")
    before = {p.name: p.read_bytes() for p in world.board.parent.iterdir() if p.is_file()}
    world.applier.one(ca.boardlib.StateDir(world.board), bad, json.loads(bad.read_text()))
    after = {p.name: p.read_bytes() for p in world.board.parent.iterdir() if p.is_file()}
    assert before == after
    detail = "question_unknown" if "question" in said else "unreadable"
    assert result(bad) == ("refused", detail)
    [line] = world.lines
    assert said in line and SECRET not in line
    world.turn()  # the next one is not held up
    assert result(good) == ("applied", None)


def test_entries_that_are_not_this_machines_are_left_alone(world):
    left = [
        world.lay("u1", document_id="machine-0002"),
        world.lay("u1", folder=world.entries / "stopped"),
        world.lay("u1", document_id=None),
        world.lay("u1", folder=world.entries.with_name("notes.entries")),
    ]
    broken = world.lay("u1")
    broken.write_text('{"kind": "ans')
    world.turn()
    assert [result(f) for f in (*left, broken)] == [None] * 5 and world.answers() == []


def test_what_fails_here_is_no_refusal(world, monkeypatch):
    file, real = world.lay("u1"), ca.answerlib.apply

    def busy(*_a, **_k):
        raise ca.boardlib.BoardError(SECRET)

    monkeypatch.setattr(ca.answerlib, "apply", busy)
    world.turn()
    assert result(file) is None and SECRET not in "".join(world.lines)
    monkeypatch.setattr(ca.answerlib, "apply", real)
    world.turn(60)
    assert result(file) == ("applied", None)


def test_no_result_for_an_entry_the_carrier_took_away_meanwhile(world):
    file = world.lay("u7")
    gh = world.applier.run

    def stops(argv, **kw):
        file.unlink()
        return gh(argv, **kw)

    world.applier.run = stops
    world.turn()
    assert list(world.entries.iterdir()) == []
