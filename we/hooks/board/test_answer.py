"""answer.py only appends: earlier lines stay, each click is one JSON line."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import answer


@pytest.fixture
def path(tmp_path):
    """The answers file beside a board that holds the questions the presses name."""
    queue = [{"id": f"Q{n}", "session": "asker"} for n in range(1, 8)]
    (tmp_path / "board.json").write_text(json.dumps({"owner_queue": queue}))
    return tmp_path / "board-answers.jsonl"


def test_append_keeps_what_the_file_holds(tmp_path):
    path = tmp_path / "we-state" / "board-answers.jsonl"
    answer.append(str(path), "Q1", "accept", "2026-10-30T18:12:00.000Z", "Orchestrator")
    answer.append(str(path), "Q1", "followup", "2026-10-30T18:13:00.000Z", None)
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert lines == [
        {
            "id": "Q1",
            "answer": "accept",
            "ts": "2026-10-30T18:12:00.000Z",
            "session": "Orchestrator",
        },
        {"id": "Q1", "answer": "followup", "ts": "2026-10-30T18:13:00.000Z", "session": None},
    ]


def test_an_unknown_answer_writes_nothing(tmp_path):
    path = tmp_path / "board-answers.jsonl"
    with pytest.raises(ValueError):
        answer.append(str(path), "Q1", "yes", "t", "Orchestrator")
    assert not path.exists()


def test_main_takes_the_session_as_optional_last_argument(path):
    assert answer.main(["answer.py", str(path), "Q2", "followup", "t"]) == 0
    assert json.loads(path.read_text())["session"] is None
    assert answer.main(["answer.py", str(path)]) == 2


def test_deny_and_read_are_answers_too(tmp_path):
    path = tmp_path / "board-answers.jsonl"
    answer.append(str(path), "Q3", "deny", "t1", "lead")
    answer.append(str(path), "N7", "read", "t2", None)
    assert [json.loads(line)["answer"] for line in path.read_text().splitlines()] == [
        "deny",
        "read",
    ]


def test_update_is_an_answer(path):
    assert answer.main(["answer.py", str(path), "Q4", "update", "t", "lead"]) == 0
    assert json.loads(path.read_text()) == {
        "id": "Q4",
        "answer": "update",
        "ts": "t",
        "session": "lead",
    }


def test_refresh_writes_a_rebuild_line_for_the_coordinator(tmp_path):
    path = tmp_path / "board-answers.jsonl"
    assert answer.main(["answer.py", str(path), "rebuild", "rebuild", "t", "foxy"]) == 0
    assert json.loads(path.read_text()) == {
        "id": "rebuild",
        "answer": "rebuild",
        "ts": "t",
        "session": "foxy",
    }


def test_a_pane_line_carries_no_via_and_the_command_line_refuses_one(path, capsys):
    assert answer.main(["answer.py", str(path), "Q1", "accept", "t", "lead", "--via", "chat"]) == 2
    assert "board.py answer" in capsys.readouterr().err
    assert not path.exists()
    assert answer.main(["answer.py", str(path), "Q1", "accept", "t", "lead"]) == 0
    assert "via" not in json.loads(path.read_text())


def test_append_takes_via_and_quote_from_board_py(tmp_path):
    path = tmp_path / "board-answers.jsonl"
    line = answer.append(str(path), "Q1", "deny", "t", "lead", via="chat", quote="no")
    assert (
        json.loads(path.read_text())
        == line
        == {
            "id": "Q1",
            "answer": "deny",
            "ts": "t",
            "session": "lead",
            "via": "chat",
            "quote": "no",
        }
    )


@pytest.mark.parametrize(
    "closer, note",
    [
        ("pr_merged", "Q7 is already settled: PR merged"),
        ("pr_closed", "Q7 is already settled: PR closed"),
    ],
)
def test_a_press_on_a_merge_closed_question_writes_nothing_and_names_why(
    path, capsys, closer, note
):
    """Red arm (24.11.): a press on a card close-merged closed after the render was appended and
    lost silently; now the pane gets exit 4 and the note to show."""
    answer.append(str(path), "Q7", closer, "2026-11-24T21:06:08Z", "close-merged")
    before = path.read_text()
    assert (
        answer.main(["answer.py", str(path), "Q7", "accept", "2026-11-24T21:07:00Z", "foxy"]) == 4
    )
    assert capsys.readouterr().err.strip() == note
    assert path.read_text() == before
    # Read and Refresh are no answers to the question: they still write
    assert answer.main(["answer.py", str(path), "Q7", "read", "2026-11-24T21:07:00Z"]) == 0


def test_the_pane_cannot_write_close_merged_kinds(tmp_path):
    path = tmp_path / "a.jsonl"
    assert answer.main(["answer.py", str(path), "Q7", "pr_merged", "t"]) == 2
    assert not path.exists()


@pytest.mark.parametrize("closer", ["accept", "deny", "withdraw"])
def test_a_press_after_an_earlier_answer_is_a_recorded_duplicate(path, closer):
    """As in `board.py answer`; a repeated Accept retries a failed go comment."""
    answer.append(str(path), "Q7", closer, "2026-11-24T21:06:08Z", "foxy")
    press = ["answer.py", str(path), "Q7", "accept", "2026-11-24T21:07:00Z", "foxy"]
    assert answer.main(press) == 0
    assert [json.loads(x)["answer"] for x in path.read_text().splitlines()] == [closer]
    [dup] = (path.parent / "board-questions.jsonl").read_text().splitlines()
    assert json.loads(dup)["outcome"] == "duplicate-answer"
