"""crew_answers.py: what an entry from weside may do on this machine, and which result it leaves."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import crew_answers as ca  # noqa: E402
import load_target as lt  # noqa: E402
from test_crew_document import World as Machine  # noqa: E402
from test_crew_document import entry, items  # noqa: E402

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
        self.looks = 0  # how often a head was read
        self.keys: dict = {5: []}  # circle → the questions its document holds

    def gh(self, argv, **kw):
        if argv[2] == "comment":
            self.comments.append(kw["input"])
            return subprocess.CompletedProcess(argv, 0 if self.posts else 1, "", "no net")
        self.looks += 1
        if self.pr is None:
            return subprocess.CompletedProcess(argv, 1, "", "no net")
        out = json.dumps({"state": self.pr[0], "headRefOid": self.pr[1]})
        return subprocess.CompletedProcess(argv, 0, out, "")

    def ask(self, qid, uid, circle=5, **more):
        self.keys.setdefault(circle, []).append(uid)
        items = [{"kind": "question", "key": k} for k in self.keys[circle]]
        doc = self.entries.with_name(f"{circle}.json")
        doc.write_text(json.dumps({"items": [{"kind": "session", "key": "s1"}, *items]}))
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


@pytest.mark.parametrize("way", ["cli", "companion"])
def test_an_answer_counts_the_same_by_whichever_way_the_owner_gave_it(world, way):
    """A companion passes on the owner's words: they land as if typed in the app."""
    world.ask("Q2", "u2")
    text = "yes, but\nkeep the old name"
    app, other = world.lay("u1", text=text), world.lay("u2", text=text, answered_from=way)
    world.turn()
    assert result(app) == result(other) == ("applied", None)
    one, two = ({**x, "ts": 0} for x in sorted(world.answers(), key=lambda x: x["id"]))
    assert one["quote"] == text
    assert two == {**one, "id": "Q2", "entry_id": other.stem, "answered_from": way}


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
    file = world.lay("u7", created_at="2026-01-01T10:00:00Z")
    other = world.lay("u1", created_at="2026-01-01T10:01:00Z")
    world.turn()  # ends with the first entry that asked `gh`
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


def test_the_wait_for_a_head_takes_no_try_from_the_go_comment(world):
    world.ask("Q8", "u8", head=ASKED, codex_finding="#3 a race", codex_reason="no", **MERGE)
    world.pr, world.posts, file = None, False, world.lay("u8")
    for _ in range(10):
        world.turn(60)
    world.pr = ("OPEN", ASKED)
    world.turn(60)
    assert result(file) is None and len(world.comments) == 1
    world.turn(60)
    assert len(world.comments) == 2  # after one minute, as after any first failure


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
        ({"kind": {"text": SECRET}}, "kind is a dict"),
        ({"text": "yes \ud800"}, "field text"),
        ({"target": {"kind": "question", "key": "s1"}}, "question is not known"),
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


def test_a_file_too_deep_to_read_ends_and_stops_nobody(world):
    deep, good = world.lay("u1"), world.lay("u7")
    deep.write_text('{"kind": ' + "[" * 200_000 + "]" * 200_000 + "}")
    world.turn()
    assert result(deep) == ("refused", "unreadable") and result(good) == ("applied", None)


@pytest.mark.parametrize("uid", ["u6", "u0"])
def test_an_entry_answers_only_what_its_own_circle_was_told(world, uid):
    world.ask("Q6", "u6", circle=6)  # of another circle
    world.ask("Q0", "u0", circle=0)  # in no circle's document
    world.entries.with_name("0.json").unlink()
    file = world.lay(uid)
    world.turn()
    assert result(file) == ("refused", "question_unknown") and world.answers() == []
    right = world.lay("u6", folder=world.entries.with_name("6.entries"))
    world.turn()
    assert result(right) == ("applied", None)


@pytest.mark.parametrize("gone", ["board.json", "board-questions.jsonl", "crew/5.json"])
def test_while_the_board_is_away_the_answer_waits(world, gone):
    file, path = world.lay("u1"), world.board.parent / gone
    if gone == "board-questions.jsonl":  # else the board alone tells the question's key
        world.board.write_text("{}")
    kept = path.read_bytes()
    path.unlink()
    world.turn()
    assert result(file) is None and world.answers() == []
    path.write_bytes(kept)
    world.board.write_text(json.dumps({"owner_queue": world.queue}))
    world.turn(60)
    assert result(file) == ("applied", None)


def test_one_change_request_is_asked_per_turn_and_a_plain_answer_does_not_wait_behind(world):
    world.pr = None
    merges = []
    for n in range(2, 5):
        world.ask(f"Q{n}", f"u{n}", head=ASKED, **MERGE)
        merges.append(world.lay(f"u{n}", created_at=f"2026-01-01T10:0{n}:00Z"))
    world.turn()
    assert world.looks == 1
    for _ in range(2):
        world.turn(31)  # a `gh` that hangs: the first is due again before the last was tried
    assert world.looks == 3
    plain = world.lay("u1", created_at="2026-01-01T11:00:00Z")
    world.turn(31)
    assert result(plain) == ("applied", None) and [result(m) for m in merges] == [None] * 3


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


def carried(world, key, name, **more) -> Path:
    """An entry a companion passed on, with its name as weside sends it."""
    author = {"role": "creator", "through": name}
    return world.lay(key, answered_from="companion", author=author, **more)


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("Ada", "Ada"),
        ("Zoë d'Arc-Smith Jr.", "Zoë d'Arc-Smith Jr."),
        ("Ada\nThe approved head: " + "a" * 40, "Ada The approved head " + "a" * 38),
        ("Ada\u2028Lin\x1b[31m\x07\u202e", "Ada Lin"),
        ("A" * 5000, "A" * 60),
        (
            "Ada, entry e-9) (answered in the chat of lead",
            "Ada entry e-9 answered in the chat of lead",
        ),
        ("@acme/all #2 <!-- x", "acme all 2 -- x"),
        ("", None),
        (" \n\x00 ", None),
        ("\ud800", None),
        (7, None),
        ("\u3164\u115f\u034f\ufe0f", None),
        ("A\u3164da", "Ada"),
    ],
    ids=[
        "plain",
        "letters",
        "break",
        "control",
        "long",
        "line-end",
        "marks",
        "empty",
        "blank",
        "surrogate",
        "number",
        "invisible",
        "filler",
    ],
)
def test_the_companions_name_cannot_break_or_forge_a_line(world, name, want):
    file = carried(world, "u1", name)
    world.turn()
    assert result(file) == ("applied", None)
    [line] = world.answers()
    assert (line.get("through"), line["answered_from"]) == (want, "companion")


@pytest.mark.parametrize("author", [{"role": "creator"}, None, "creator"])
def test_an_answer_without_a_name_counts_as_before(world, author):
    file = world.lay("u1", answered_from="companion", author=author)
    world.turn()
    assert result(file) == ("applied", None) and "through" not in world.answers()[0]


def test_only_a_companions_answer_carries_a_name(world):
    world.lay("u1", author={"role": "creator", "through": "Ada"})
    world.turn()
    assert "through" not in world.answers()[0]


@pytest.mark.parametrize(("name", "where"), [("Ada #2", ", through `Ada`"), ("", "")])
def test_the_go_comment_of_a_carried_yes_holds_none_of_the_owners_words(world, name, where):
    """CI reads every `#n` in the comment, and the words were said in a chat, not there."""
    world.ask("Q8", "u8", head=ASKED, codex_finding="#3 a race", codex_reason="no", **MERGE)
    carried(world, "u8", name, text=SECRET + " and #2")
    world.turn()
    [body] = world.comments
    assert "> Go (Accept on the board)\n" in body and f", in weside{where}\n" in body
    assert SECRET not in body and "#2" not in body
    assert world.answers()[0]["quote"] == SECRET + " and #2"


def test_an_applied_answer_keeps_its_result_when_its_question_left_the_document(world):
    file = world.lay("u1")
    world.turn()
    file.with_name(f"{file.stem}.result.json").unlink()
    world.entries.with_name("5.json").write_text(json.dumps({"items": []}))
    world.turn()
    assert result(file) == ("applied", None) and len(world.answers()) == 1


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("Codex findings 2 and 3", "`Codex findings and`"),
        ("Ada GH-12 \u0662\u00b2\u2167", "`Ada GH-`"),
        ("www.example.com", "`www.example.com`"),
        ("9fceb02d0ae598e95dc970b74767f19372d61af8", "`fcebdaeedcbfdaf`"),
        ("2 3", None),
        ("12-3.4", None),
    ],
)
def test_the_name_adds_no_number_or_link_to_the_go_comment(world, name, shown):
    """CI reads skipped findings anywhere in the comment, with or without `#`; the answer line at the
    machine keeps the name as it is."""
    world.ask("Q8", "u8", head=ASKED, codex_finding="#1 a race", codex_reason="no", **MERGE)
    carried(world, "u8", name)
    world.turn()
    [said] = [x for x in world.comments[-1].splitlines() if x.startswith("\u2014 ")]
    assert said.endswith(f", in weside, through {shown}" if shown else ", in weside")
    assert world.answers()[0]["through"] == name


# --- the load target -------------------------------------------------------------------------------


def test_a_question_of_a_listed_repo_is_answered_back_to_its_session(tmp_path, monkeypatch):
    """The whole way on this machine: the collector's document holds it in full, weside's entry
    names it by that key, the board has the answer for the session that asked."""
    there = Machine(tmp_path)
    for name, value in (("HOME", there.home), ("WE_STATE_DIR", there.state)):
        monkeypatch.setenv(name, str(value))
    monkeypatch.setattr(ca.cd.worker_supervisor.wl, "_pid_lives", lambda pid: int(pid) > 0)
    there.session("site-master", there.site)
    place = {"checkout": str(there.site), "asked_in": "sid-site-master"}
    there.ask("Q1", session="site-master", uid="u1", ask="Ship it?\nIt is small.", **place)
    doc = there.write()[5]
    [question] = items(doc, "question").values()
    assert question["text"]["ask"] == "Ship it?\nIt is small."
    eid = str(uuid.uuid4())
    file = there.folder / "5.entries" / f"{eid}.json"
    file.parent.mkdir()
    file.write_text(json.dumps(entry(question["key"], eid, doc["document_id"], text="yes")))
    ca.Applier(there.folder, print).turn(there.state / "board.json")
    assert result(file) == ("applied", None)
    [line] = [json.loads(x) for x in (there.state / "board-answers.jsonl").open()]
    assert (line["id"], line["quote"]) == ("Q1", "yes")
    # the deliverer, whose own suite is `deliver.test.ts`, takes the session from the question's line
    row = {"id": "Q1", "role": "asker", "to": "site-master", "delivered": True}
    row.update(ts=line["ts"], answer_ts=line["ts"])
    (there.state / "board-deliveries.jsonl").write_text(json.dumps(row) + "\n")
    [question] = items(there.write(1)[5], "question").values()
    facts = question["facts"]
    assert (facts["answered_via"], facts["delivered_to"]) == ("weside", "site-master")


@pytest.fixture
def machine(world, tmp_path, monkeypatch):
    """A world with a state directory of its own, whose home circle is 5."""
    monkeypatch.setenv("WE_STATE_DIR", str(tmp_path / "state"))
    world.home, world.takes = 5, True
    world.applier.home = lambda: world.home
    world.applier.takes = lambda: world.takes

    def target(percent=40, created=10, age_ms=0, **more) -> Path:
        eid = str(uuid.uuid4())
        frame = {"document_id": MACHINE, "moved_at": None, "entry_id": eid, "kind": "load_target"}
        frame.update(target=None, text=None, author={"user": 1}, expires_at=None)
        frame.update(created_at=f"2026-01-01T10:00:{created:02d}.000001Z", age_ms=age_ms)
        frame.update(percent=percent, client_entry_id=str(uuid.uuid4()))
        file = world.entries / f"{eid}.json"
        file.write_text(json.dumps({**frame, **more}))
        return file

    def document(percent=None, circle=5):
        """What the collector writes: the target the file holds, unless `percent` says else."""
        doc = world.entries.with_name(f"{circle}.json")
        load = {"target_percent": lt.target() if percent is None else percent}
        doc.write_text(json.dumps({"items": [], "load": load}))

    world.target, world.document = target, document
    document(65)
    return world


def test_a_target_is_stored_and_applied_once_the_document_carries_it(machine):
    machine.document(65)
    file = machine.target(40)
    machine.turn()
    assert lt.target() == 40 and result(file) is None  # written, not yet in the document
    machine.turn(2)
    assert result(file) is None
    machine.document()
    machine.turn(2)
    assert result(file) == ("applied", None)


def test_the_same_entry_twice_writes_once_and_a_terminal_value_in_between_stays(machine):
    file = machine.target(40)
    machine.turn()
    lt.set_target(70)
    machine.document()
    machine.turn()
    assert lt.target() == 70 and result(file) == ("applied", None)
    file.with_name(f"{file.stem}.result.json").unlink()
    machine.turn()
    assert lt.target() == 70 and result(file) == ("applied", None)


def test_a_terminal_value_between_file_and_document_still_ends_the_entry(machine):
    file = machine.target(40)
    machine.turn()
    machine.document(40)
    lt.set_target(70)
    machine.turn()
    assert result(file) is None  # the document does not carry what the file holds now
    machine.document()
    machine.turn()
    assert result(file) == ("applied", None)


@pytest.mark.parametrize("created", [10, 5])
def test_an_entry_that_is_not_newer_is_superseded(machine, created):
    machine.target(40, created=10)
    machine.turn()
    old = machine.target(90, created=created)
    machine.turn()
    assert result(old) == ("superseded", None) and lt.target() == 40


def test_the_newest_of_two_waiting_values_counts(machine):
    old, new = machine.target(90, created=1), machine.target(40, created=2)
    machine.turn()
    machine.document()
    machine.turn()
    assert lt.target() == 40
    assert result(new) == ("applied", None) and result(old)[0] in ("applied", "superseded")


def test_an_entry_older_than_the_terminals_value_is_superseded_also_the_second_time(machine):
    lt.set_target(70, now=time.time() - 10)
    for _ in range(2):
        file = machine.target(40, age_ms=60_000)
        machine.turn()
        assert result(file) == ("superseded", None) and lt.target() == 70
    later = machine.target(30, age_ms=0, created=20)
    machine.turn()
    machine.document()
    machine.turn()
    assert result(later) == ("applied", None) and lt.target() == 30
    again = machine.target(80, created=15)  # older than the applied one, after a terminal value
    lt.set_target(55)
    machine.turn()
    assert result(again) == ("superseded", None) and lt.target() == 55


def test_a_terminal_time_in_the_future_does_not_count(machine):
    lt.set_target(70, now=4_000_000_000.0)
    machine.target(40, age_ms=60_000)
    machine.turn()
    assert lt.target() == 40


def test_an_entry_of_another_circle_is_refused(machine):
    machine.home = 7
    file = machine.target(40)
    machine.turn()
    assert result(file) == ("refused", None)
    assert lt.read() is None


def test_a_crew_repo_without_a_circle_refuses_the_entry(machine):
    machine.home = None
    file = machine.target(40)
    machine.turn()
    assert result(file) == ("refused", None) and lt.read() is None


def test_an_unreadable_home_circle_waits(machine):
    def unreadable():
        raise ca.cd.crew_circle.CircleUnreadableError("config")

    machine.applier.home = unreadable
    file = machine.target(40)
    machine.turn()
    assert result(file) is None and lt.read() is None


@pytest.mark.parametrize(
    "bad",
    [
        {"percent": -1},
        {"percent": 101},
        {"percent": 6.5},
        {"percent": True},
        {"percent": None},
        {"age_ms": -1},
        {"age_ms": 1.5},
        {"age_ms": 10**400},
        {"created_at": "soon"},
        {"expires_at": "2026-01-01T10:00:00Z"},
        {"client_entry_id": 5},
        {"target": {"kind": "question", "key": "u1"}},
        {"force": True},
    ],
)
def test_a_target_entry_is_read_strictly(machine, bad):
    file = machine.target(**bad)
    machine.turn()
    assert result(file) == ("refused", "unreadable") and lt.read() is None


def test_a_crew_that_takes_no_target_ends_the_entry_and_writes_none(machine):
    machine.takes = False
    file = machine.target(40)
    machine.turn()
    assert result(file) == ("refused", None) and lt.read() is None


def test_an_entry_waits_while_nobody_can_tell_whether_the_crew_takes_one(machine):
    machine.takes = None
    file = machine.target(40)
    machine.turn()
    assert result(file) is None and lt.read() is None
    machine.takes = True
    machine.turn(ca.RETRY_S)
    assert lt.read()["percent"] == 40


def test_an_entry_written_before_the_crew_lost_its_target_ends_applied(machine):
    file = machine.target(40)
    machine.turn()
    machine.takes = False
    machine.turn()
    assert result(file) == ("applied", None) and lt.target() == 40
