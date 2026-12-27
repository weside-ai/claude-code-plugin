"""deliveries.py only appends checked rows: earlier lines stay, a bad row writes nothing."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deliveries

ROW = {
    "id": "Q1",
    "answer_ts": "2026-11-03T16:00:00.000Z",
    "to": "asker",
    "role": "asker",
    "click_ts": "2026-11-03T16:00:00.000Z",
    "ts": "2026-11-03T16:00:03.000Z",
    "delivered": True,
}


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_append_keeps_what_the_file_holds(tmp_path):
    path = tmp_path / "we-state" / "board-deliveries.jsonl"
    deliveries.append(str(path), [{"epoch": "2026-11-03T15:00:00.000Z"}])
    deliveries.append(str(path), [ROW, {**ROW, "role": "coordinator", "to": "coord"}])
    assert lines(path) == [
        {"epoch": "2026-11-03T15:00:00.000Z"},
        ROW,
        {**ROW, "role": "coordinator", "to": "coord"},
    ]


@pytest.mark.parametrize(
    "bad",
    [
        {**ROW, "role": "reader"},
        {**ROW, "delivered": "yes"},
        {**ROW, "reason": 3},
        {**ROW, "extra": 1},
        {k: v for k, v in ROW.items() if k != "click_ts"},
        {"epoch": ""},
        ["Q1"],
    ],
)
def test_a_bad_row_writes_nothing_not_even_the_good_ones(tmp_path, bad):
    path = tmp_path / "board-deliveries.jsonl"
    with pytest.raises(ValueError):
        deliveries.append(str(path), [ROW, bad])
    assert not path.exists()


def test_main_appends_each_argument_as_one_row_and_refuses_with_exit_1(tmp_path, capsys):
    path = tmp_path / "d.jsonl"
    refused = {**ROW, "delivered": False, "reason": "No agent named 'asker' is reachable."}
    assert deliveries.main(["deliveries.py", "append", str(path), json.dumps(refused)]) == 0
    assert lines(path) == [refused]
    assert deliveries.main(["deliveries.py", "append", str(path), json.dumps({"id": 1})]) == 1
    assert "id must be a string" in capsys.readouterr().err
    assert deliveries.main(["deliveries.py", "rewrite", str(path), "{}"]) == 2
    assert lines(path) == [refused]


def test_the_held_notice_fixture_is_the_text_the_delivery_tests_raise():
    here = Path(__file__).resolve().parent
    notice = (here / "fixtures" / "delivery-notice.txt").read_text(encoding="utf-8").strip()
    assert notice.startswith("[Cross-session delivery notice]")
    assert "'" not in notice
    assert f"'{notice}'" in (here / "deliver.test.ts").read_text(encoding="utf-8")


def test_an_owner_copy_is_a_ledger_row(tmp_path):
    """Claude Review on #201: the deliverer writes `owner` rows; refusing them sent the copy again
    on every tick."""
    path = tmp_path / "board-deliveries.jsonl"
    deliveries.append(str(path), [{**ROW, "role": "owner", "to": "ada"}])
    assert json.loads(path.read_text())["role"] == "owner"


# ── the mark ──

NOW = datetime(2026, 11, 3, 16, 0, tzinfo=timezone.utc)
RACE = """
import sys; sys.path.insert(0, sys.argv[1]); import deliveries
sys.stdin.readline(); sys.exit(deliveries.main(["deliveries.py", "mark", "take", *sys.argv[2:]]))
"""


def held(board):
    return json.loads(board.with_name("board-deliverer.json").read_text())


def test_two_sessions_at_once_get_one_mark(tmp_path):
    board = tmp_path / "board.json"
    here = str(Path(deliveries.__file__).parent)
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", RACE, here, str(board), f"s-{n}"], stdin=subprocess.PIPE
        )
        for n in range(4)
    ]
    for p in procs:
        p.stdin.write(b"go\n")
        p.stdin.flush()
    codes = [p.wait(timeout=60) for p in procs]
    assert sorted(codes) == [0, 3, 3, 3]
    assert held(board)["holder"] == f"s-{codes.index(0)}"


def test_the_mark_is_renewed_by_its_holder_and_taken_once_expired(tmp_path):
    board = tmp_path / "board.json"
    at = lambda s: NOW + timedelta(seconds=s)  # noqa: E731
    assert deliveries.mark("take", board, "a", at(0))
    assert not deliveries.mark("take", board, "b", at(59))
    assert deliveries.mark("take", board, "a", at(20))  # renewed: the holder keeps its start
    assert held(board) == {
        "holder": "a",
        "since": "2026-11-03T16:00:00.000Z",
        "expires": "2026-11-03T16:01:20.000Z",
    }
    assert not deliveries.mark("take", board, "b", at(79))
    assert deliveries.mark("take", board, "b", at(80))
    assert not deliveries.mark("drop", board, "a", at(81))  # only the holder gives it back
    assert deliveries.mark("drop", board, "b", at(82))
    assert held(board)["holder"] is None
    assert deliveries.mark("take", board, "a", at(82))
    assert held(board)["since"] == "2026-11-03T16:01:22.000Z"


def test_a_mark_that_ends_further_ahead_than_one_lasts_is_none(tmp_path):
    """The clock was an hour ahead when it was written, and the holder ended."""
    board = tmp_path / "board.json"
    assert deliveries.mark("take", board, "a", NOW + timedelta(hours=1))
    assert deliveries.mark("take", board, "b", NOW)
    assert held(board)["expires"] == "2026-11-03T16:01:00.000Z"


def test_a_holder_whose_clock_was_set_back_begins_anew(tmp_path):
    board = tmp_path / "board.json"
    assert deliveries.mark("take", board, "a", NOW + timedelta(hours=1))
    assert deliveries.mark("take", board, "a", NOW)
    assert held(board)["since"] == "2026-11-03T16:00:00.000Z"  # its ten minutes count from here


def test_a_torn_mark_is_replaced(tmp_path):
    (tmp_path / "board-deliverer.json").write_text('{"holder": "a", "exp')
    assert deliveries.mark("take", tmp_path / "board.json", "b", NOW)
