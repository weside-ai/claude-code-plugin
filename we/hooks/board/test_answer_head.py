"""answer.py `apply`, the one place an answer takes effect: a change request on a newer head, one already
merged, the lock, and an entry that comes twice."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import answer
import board as boardlib

PR = "https://github.com/o/r/pull/5"
ASKED, MOVED = "a" * 40, "b" * 40
MERGE = {
    "id": "Q7",
    "session": "asker",
    "cause": "merge-go",
    "pr_url": PR,
    "one_way": "money",
    "head": ASKED,
    "ask": "Merge it?",
}


@pytest.fixture
def state(tmp_path):
    items = [MERGE, {"id": "Q8", "session": "asker", "cause": "prod", "ask": "Release 1.2?"}]
    (tmp_path / "board.json").write_text(json.dumps({"owner_queue": items}))
    return boardlib.StateDir(tmp_path / "board.json")


def gh(pr_state="OPEN", head=ASKED, code=0, calls=None):
    def run(argv, **_kw):
        if calls is not None:
            calls.append(argv)
        out = json.dumps({"state": pr_state, "headRefOid": head})
        return SimpleNamespace(returncode=code, stdout=out if not code else "", stderr="no net")

    return run


@pytest.mark.parametrize("via", [None, "chat", "weside"])
def test_an_accept_on_a_moved_head_counts_and_names_the_head_it_was_asked_on(state, via):
    got = answer.apply(state, "Q7", "accept", "foxy", via=via, run=gh(head=MOVED))
    assert got["outcome"] == "applied"
    [line] = state.answers()
    assert (line["answer"], line["head"]) == ("accept", ASKED)
    assert state.status("Q7")[0] == "answered: accept"


def test_a_line_of_an_older_log_stays_readable_and_closes_nothing(state):
    old = {"id": "Q7", "answer": "stale_head", "ts": "2026-12-01T10:00:00Z", "entry_id": "e1"}
    state.answers_path.write_text(json.dumps({**old, "head": ASKED, "head_now": MOVED}) + "\n")
    assert state.status("Q7")[0] == "open"
    again = answer.apply(state, "Q7", "accept", None, via="weside", entry_id="e1", run=gh())
    assert again["outcome"] == "stale_head"
    assert answer.apply(state, "Q7", "accept", "foxy", run=gh())["outcome"] == "applied"
    assert state.status("Q7")[0] == "answered: accept"


def test_a_no_asks_nobody_for_the_head(state):
    calls = []
    assert answer.apply(state, "Q7", "deny", "foxy", run=gh(calls=calls))["outcome"] == "applied"
    assert answer.apply(state, "Q8", "accept", "foxy", run=gh(calls=calls))["outcome"] == "applied"
    assert calls == []


@pytest.mark.parametrize("head", [ASKED, MOVED])
@pytest.mark.parametrize("via", [None, "chat", "weside"])
def test_an_accept_on_a_merged_pr_closes_the_question_as_done(state, head, via):
    got = answer.apply(state, "Q7", "accept", "foxy", via=via, run=gh("MERGED", head))
    assert got["outcome"] == "already_merged"
    [line] = state.answers()
    assert (line["answer"], line["detail"], line["pr"]) == ("pr_merged", "already_merged", PR)
    assert state.status("Q7")[0] == "answered: pr_merged"


def test_the_lock_is_free_while_the_head_is_read(state, monkeypatch):
    monkeypatch.setattr(boardlib, "LOCK_WAIT_S", 0.2)

    def hangs(_argv, **_kw):
        state.write_board(lambda b: b.update(topic="written meanwhile"))
        raise subprocess.TimeoutExpired("gh", answer.GH_TIMEOUT_S)

    assert answer.apply(state, "Q7", "accept", "foxy", run=hangs)["outcome"] == "applied"
    assert state.board()["topic"] == "written meanwhile"


def test_the_check_and_the_line_share_the_lock(state):
    """A question closed while the head was read stays closed by what closed it."""

    def closes(argv, **kw):
        state.append_answer("Q7", "deny", "other")
        return gh()(argv, **kw)

    got = answer.apply(state, "Q7", "accept", "foxy", run=closes)
    assert (got["outcome"], got["status"]) == ("closed", "answered: deny")
    assert [a["answer"] for a in state.answers()] == ["deny"]


def test_an_unread_state_holds_an_app_answer_and_lets_a_click_through(state):
    unread = gh(code=1)
    assert answer.apply(state, "Q7", "accept", None, via="weside", run=unread) == {
        "outcome": "state_unread"
    }
    assert state.answers() == []
    assert answer.apply(state, "Q7", "accept", "foxy", run=unread)["outcome"] == "applied"
    assert state.answers()[0]["head"] == ASKED  # the go names its head all the same


@pytest.mark.parametrize("kind", ["accept", "deny", "followup", "update"])
def test_the_same_entry_works_once(state, kind):
    entry = {"via": "weside", "entry_id": "e1", "answered_at": "2026-11-02T10:00:00Z"}
    first = answer.apply(state, "Q8", kind, None, quote="hm", **entry)
    again = answer.apply(state, "Q8", kind, None, quote="hm", **entry)
    assert (first["outcome"], again["outcome"]) == ("applied", "applied")
    [line] = state.answers()
    assert again["line"] == first["line"] == line
    assert (line["entry_id"], line["answered_at"]) == ("e1", entry["answered_at"])
    assert line["ts"] > line["answered_at"]  # the deliverer skips what is older than its start


def test_a_repeated_entry_posts_the_go_comment_that_failed(state):
    item = {**MERGE, "codex_finding": "#1 loop", "codex_reason": "capped"}
    state.write_board(lambda b: b.update(owner_queue=[item]))
    posts = []

    def run(argv, **kw):
        if argv[1:3] == ["pr", "view"]:
            return gh(head=MOVED)(argv)
        posts.append(kw["input"])
        return SimpleNamespace(returncode=len(posts) == 1, stdout="url", stderr="down")

    entry = {"via": "weside", "entry_id": "e1", "run": run}
    assert answer.apply(state, "Q7", "accept", None, **entry)["go"] == (False, "down")
    assert answer.apply(state, "Q7", "accept", None, **entry)["go"] == (True, "url")
    assert answer.apply(state, "Q7", "accept", None, **entry)["go"] is None
    assert len(posts) == 2 and len(state.answers()) == 1
    assert "in weside" in posts[0]
    # the skip is bound to the head the question named, never to a later one
    assert all(
        p.startswith(f"<!-- board-go Q7 head={ASKED} -->\n") and MOVED not in p for p in posts
    )


def test_an_answer_finds_its_question_by_key_not_by_number(state):
    state.append_question({"id": "Q8", "ts": "t", "outcome": "posted", "uid": "new"})
    got = answer.apply(state, "Q8", "accept", None, via="weside", key="old")
    assert got["outcome"] == "unknown" and state.answers() == []
    got = answer.apply(state, "Q8", "accept", None, via="weside", key="new")
    assert got["outcome"] == "applied"


@pytest.mark.parametrize("outcome", ["withdrawn", "superseded", "replaced"])
def test_a_question_taken_off_the_board_takes_no_answer(state, outcome):
    state.append_question({"id": "Q9", "ts": "t", "outcome": "posted"})
    state.append_question({"id": "Q9", "ts": "t", "outcome": outcome})
    got = answer.apply(state, "Q9", "accept", "foxy")
    assert (got["outcome"], got["status"]) == ("closed", outcome)
    assert answer.apply(state, "Q99", "accept", "foxy")["outcome"] == "unknown"
    assert state.answers() == []


@pytest.mark.parametrize(
    "raw, kept",
    [
        ("a\x1b[31mred\x1b[0m\x07 b\x00\x9b2J", "ared b"),
        ("x\x1b]0;title\x07y\x1b]8;;http://e\x1b\\z", "xyz"),
        ("first\r\nsecond\tthird\rfourth", "first\nsecond\tthird\nfourth"),
        ("\x1b", None),
        ("Zoë 👩‍💻", "Zoë 👩‍💻"),
        (
            "yes \x1b]but only\nafter lunch",
            "yes but only\nafter lunch",
        ),  # never ended: only itself
        ("yes\x1b]0;a\nb\x07", "yes0;a\nb"),
        ("a\u202eb\u2066c\u2069\u200b\ufeff\U000e0041d", "abcd"),
        ("a\u2028b\u2029c\x85d", "a\nb\nc\nd"),
    ],
)
def test_control_characters_never_reach_the_log(state, raw, kept):
    answer.apply(state, "Q8", "deny", "foxy", quote=raw)
    assert state.answers()[0].get("quote") == kept


def test_an_entrys_id_and_time_are_one_clean_line(state):
    entry = {"entry_id": "e1\x1b[31m\nQ9: go", "answered_at": "2026-11-02\u202e\nx"}
    for _ in range(2):
        got = answer.apply(state, "Q8", "accept", None, via="weside", **entry)
        assert got["outcome"] == "applied"
    [line] = state.answers()
    assert (line["entry_id"], line["answered_at"]) == ("e1 Q9: go", "2026-11-02 x")


def test_two_answers_on_one_question_never_share_a_time(state):
    """The ledger tells them apart by it: the second would count as delivered."""
    ts = "2026-11-03T10:00:00.999Z"
    for kind in ("followup", "update", "accept"):
        answer.apply(state, "Q8", kind, "foxy", ts=ts)
    answer.apply(state, "Q7", "deny", "foxy", ts=ts)
    want = [ts, "2026-11-03T10:00:01.000Z", "2026-11-03T10:00:01.001Z", ts]
    assert [a["ts"] for a in state.answers()] == want


def test_the_line_of_a_yes_names_its_change_request(state):
    state.write_board(lambda b: b["owner_queue"][0].pop("head"))
    assert answer.apply(state, "Q7", "accept", "foxy", run=gh())["outcome"] == "applied"
    [line] = state.answers()
    assert line["pr"] == PR and "head" not in line


def test_a_no_on_a_closed_question_off_the_board_leaves_a_trace(state):
    answer.apply(state, "Q8", "deny", "foxy")
    state.write_board(lambda b: b.update(owner_queue=[]))
    assert answer.apply(state, "Q8", "deny", "foxy")["outcome"] == "closed"
    assert [q["outcome"] for q in state.questions()] == ["duplicate-answer"]


def test_the_pane_says_why_a_yes_did_not_count(state, monkeypatch, capsys):
    path = str(state.answers_path)
    press = ["answer.py", path, "Q7", "accept", "2026-11-03T10:00:00.000Z", "foxy"]
    monkeypatch.setattr(answer.subprocess, "run", gh("MERGED"))
    assert answer.main(press) == 4
    assert capsys.readouterr().err.strip() == "Q7 is already settled: PR merged"
