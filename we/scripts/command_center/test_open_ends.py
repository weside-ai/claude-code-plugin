"""open_ends.py over fixture boards and a fake GitHub runner (`body -> response`); no network."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import crew as crew_mod  # noqa: E402
import gh_source  # noqa: E402
import open_ends  # noqa: E402

UTC = timezone.utc
UNTIL = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
HEAD = "a" * 40


def at(minutes_before: float) -> str:
    return (UNTIL - timedelta(minutes=minutes_before)).strftime("%Y-%m-%dT%H:%M:%SZ")


CREW = {
    **crew_mod.DEFAULTS,
    "roles": {"coordinator": "coord"},
    "members": {"coord": {"name": "Coord"}},
}


def jsonl(path: Path, rows: list) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def make_board(tmp: Path, project="acme", name="board.json", **extra) -> Path:
    """A stamped board with the sessions of the ACs."""
    board = tmp / name
    sessions = [
        {
            "name": "alpha-7",
            "role": "master",
            "keys": ["ABC-1"],
            "waiting_on": "coordinator",
            "since": at(170),
        },
        {"name": "ABC-12-fix", "role": "worker", "parent": "alpha-7", "keys": ["ABC-12"]},
        {"name": "beta-3", "role": "master", "waiting_on": "release", "since": at(60)},
        {"name": "Coord", "role": "coordinator"},
    ]
    doc = {"sessions": sessions, "owner_queue": [], **extra}
    board.write_text(json.dumps(doc), encoding="utf-8")
    crew_mod.stamp_path(board).write_text(project + "\n")
    return board


def question(qid, minutes, **extra):
    return {
        "id": qid,
        "ts": at(minutes),
        "since": at(minutes)[:10],
        "session": "ABC-12-fix",
        "key": "ABC-12",
        "key_title": f"title {qid}",
        **extra,
    }


def snapshot(taken, statuses):
    """A ticket snapshot as `ticket_snapshot.write` lays it out."""
    stories = {k: {"status": v} for k, v in statuses.items()}
    return {"schema_version": 2, "@taken": taken, "stories": stories, "epics": {}}


def build(board, **kw):
    return open_ends.build(board, None, CREW, UNTIL, **kw)


def by_section(doc):
    """The sections the aggregate shows (zentrale.py): owner, red, waiting."""
    owner = [r["item"] for r in doc["rows"] if r["holder"] == "owner"]
    red = [r["item"] for r in doc["rows"] if r["red"]]
    waiting = [r["item"] for r in doc["rows"] if r["holder"] != "owner" and not r["red"]]
    return owner, red, waiting


# --- a fake GitHub ---------------------------------------------------------------------------


def ctx(name, status="COMPLETED", conclusion="SUCCESS", started=None, created=None, done=None):
    return {
        "__typename": "CheckRun",
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "isRequired": False,
        "startedAt": started,
        "completedAt": done,
        "checkSuite": {"createdAt": created or at(120)},
    }


def pr(number, contexts, *, draft=False, armed=False, body="", title=None):
    return {
        "id": f"PR_{number}",
        "number": number,
        "title": title or f"feat: thing ABC-{number}",
        "body": body,
        "state": "OPEN",
        "isDraft": draft,
        "createdAt": at(600),
        "headRefName": f"feat/ABC-{number}",
        "headRefOid": HEAD,
        "baseRefName": "main",
        "mergeStateStatus": "BLOCKED",
        "reviewDecision": None,
        "labels": {"nodes": []},
        "autoMergeRequest": {"enabledAt": at(100)} if armed else None,
        "commits": {
            "nodes": [
                {
                    "commit": {
                        "oid": HEAD,
                        "committedDate": at(130),
                        "statusCheckRollup": {"contexts": {"nodes": contexts}},
                    }
                }
            ]
        },
    }


def fake_runner(prs: list, default_state="SUCCESS", default_contexts=()):
    calls = []

    def run(body):
        calls.append(body)
        q = body["query"]
        if "pullRequests(" in q:
            return {
                "data": {
                    "repository": {
                        "defaultBranchRef": {
                            "name": "main",
                            "target": {
                                "oid": "d" * 40,
                                "statusCheckRollup": {
                                    "state": default_state,
                                    "contexts": {"nodes": list(default_contexts)},
                                },
                            },
                        },
                        "pullRequests": {"nodes": [{"number": p["number"]} for p in prs]},
                    }
                }
            }
        return {"data": {"repository": {f"pr{p['number']}": p for p in prs}}}

    run.calls = calls  # type: ignore[attr-defined]
    run.fetched = []  # type: ignore[attr-defined]
    return run


def repo_doc(prs, required=("test",)):
    return gh_source.read_repo(fake_runner(prs), "acme/app", lambda _r, _b: list(required))


MISSING = "green, merge question missing"
AC2_PRS = [
    pr(21, [ctx("test")], draft=True),
    pr(22, [ctx("test", conclusion="FAILURE", done=at(30))]),
    pr(25, [ctx("test", done=at(20))]),
    pr(27, [ctx("test", status="IN_PROGRESS", conclusion=None, started=at(59))], armed=True),
    pr(28, [ctx("test", status="QUEUED", conclusion=None, created=at(61))], armed=True),
    pr(29, [ctx("test", done=at(10))], armed=True),
]


# --- AC 1 ------------------------------------------------------------------------------------


def test_foxy_section(tmp_path):
    board = make_board(
        tmp_path,
        owner_queue=[
            question("Q4", 50),
            question("Q5", 40),
            question("Q6", 30, obsolete="prompt resolved"),
            question(
                "Q8",
                20,
                cause="merge-go",
                one_way="secrets",
                pr_url="https://github.com/acme/app/pull/23",
            ),
        ],
    )
    jsonl(tmp_path / "board-answers.jsonl", [{"id": "Q5", "answer": "accept", "ts": at(5)}])
    prs = [
        pr(23, [ctx("test", done=at(15))]),  # green, not armed, but the owner holds it (Q8)
        pr(24, [ctx("test", done=at(15))], body="## What\n\nuser merge: secrets\n"),
    ]
    doc = build(board, repos=[repo_doc(prs)])
    owner, _red, _waiting = by_section(doc)
    assert owner == ["Q4", "Q8"]  # questions alone, never a change
    q4 = next(r for r in doc["rows"] if r["item"] == "Q4")
    assert (q4["holder"], q4["for"], q4["master"], q4["since"]) == (
        "owner",
        "ABC-12-fix",
        "alpha-7",
        at(50),
    )
    assert q4["age_s"] == 50 * 60
    p24 = next(r for r in doc["rows"] if r["item"] == "acme/app#24")
    assert p24["classes"] == ["user merge", MISSING] and p24["holder"] == "no holder"
    assert "obsolete questions: 1" in doc["header"]
    assert not [r for r in doc["rows"] if r["item"] in ("Q5", "Q6", "acme/app#23")]
    # a question dated by day only: the day starts at midnight in the crew's time.zone
    day_only = make_board(tmp_path, owner_queue=[question("Q7", 0, ts=None, since="2026-04-01")])
    berlin = open_ends.build(day_only, None, CREW, UNTIL, zone=ZoneInfo("Europe/Berlin"))
    q7 = next(r for r in berlin["rows"] if r["item"] == "Q7")
    assert (q7["since"], q7["since_note"]) == ("2026-03-31T22:00:00Z", "day")


# --- AC 2 ------------------------------------------------------------------------------------


def test_pr_classes(tmp_path):
    doc = build(make_board(tmp_path), repos=[repo_doc(AC2_PRS)])
    prs = {r["item"]: r for r in doc["rows"] if r["kind"] == "pr"}
    _owner, red, waiting = by_section({"rows": list(prs.values())})
    assert red == ["acme/app#22"]
    assert sorted(waiting) == ["acme/app#21", "acme/app#25", "acme/app#28"]
    assert prs["acme/app#21"]["classes"] == ["draft"]
    assert prs["acme/app#25"]["classes"] == ["green, not armed"]
    assert prs["acme/app#28"]["classes"] == ["waiting on CI"]
    assert prs["acme/app#28"]["since"] == at(61)
    assert "acme/app#27" not in prs and "acme/app#29" not in prs
    assert "open PRs acme/app: 6, waiting: 4" in doc["header"]


def test_a_user_merge_change_is_its_leaders_and_says_when_its_question_is_missing(tmp_path):
    """Missing only on a change that could be merged now: no draft, no red or unfinished check, no
    open merge question."""
    body = "user merge: secrets"
    running = ctx("test", status="IN_PROGRESS", conclusion=None, started=at(5))
    prs = [
        pr(12, [ctx("test")], body=body),
        pr(13, [ctx("test")], body=body, draft=True),
        pr(14, [ctx("test", conclusion="FAILURE", done=at(30))], body=body),
        pr(15, [running], body=body),
        pr(16, [], body=body),  # the required check is absent
        pr(17, [ctx("test")], body=body),
    ]
    ask = question("Q8", 20, cause="merge-go", pr_url="https://github.com/acme/app/pull/17")
    doc = build(make_board(tmp_path, owner_queue=[ask]), repos=[repo_doc(prs)])
    assert by_section(doc)[0] == ["Q8"]
    rows = {r["item"].split("#")[-1]: r for r in doc["rows"] if r["kind"] == "pr"}
    assert set(rows) == {"12", "13", "14", "15", "16", "17"}
    assert [n for n, r in rows.items() if MISSING in r["classes"]] == ["12"]
    # ABC-12-fix holds the key ABC-12; no line holds the others
    twelve = rows.pop("12")
    assert (twelve["holder"], twelve["for"], twelve["master"]) == ("ABC-12-fix", "", "alpha-7")
    assert {r["holder"] for r in rows.values()} == {"no holder"}
    assert rows["14"]["red"]


def test_a_change_with_nothing_to_wait_for_lacks_its_question(tmp_path):
    """No check on the head and none required by the base."""
    body = "user merge: secrets"
    prs = [pr(12, [], body=body), pr(13, [], body=body, draft=True)]
    for required, missing in ((), ["acme/app#12"]), (("test",), []):
        doc = build(make_board(tmp_path), repos=[repo_doc(prs, required=required)])
        assert [r["item"] for r in doc["rows"] if MISSING in r["classes"]] == missing, required


def test_an_unread_board_says_no_question_is_missing(tmp_path):
    prs = [pr(12, [ctx("test")], body="user merge: secrets")]
    doc = build(tmp_path / "none.json", repos=[repo_doc(prs)])
    [row] = [r for r in doc["rows"] if r["kind"] == "pr"]
    assert (row["classes"], row["holder"]) == (["user merge"], "no holder")


def test_a_change_is_led_by_the_line_that_names_its_repo_too(tmp_path):
    """Two repos have a PR 7: a line that names a repo leads that one alone, a bare number any."""
    board = make_board(tmp_path)
    red = [pr(7, [ctx("test", conclusion="FAILURE", done=at(30))])]
    repos = [{**repo_doc(red), "repo": repo} for repo in ("acme/other", "acme/infra")]

    def leaders(*values):
        lines = [{"name": f"s{n}", "role": "master", "pr": v} for n, v in enumerate(values)]
        board.write_text(json.dumps({"sessions": lines, "owner_queue": []}))
        rows = build(board, repos=repos)["rows"]
        return {r["item"]: r["holder"] for r in rows}

    other, infra = "acme/other#7", "acme/infra#7"
    url = "https://github.com/acme/{}/pull/7"
    for named in ("acme/other#7", "Acme/Other#7", url.format("other")):
        assert leaders(named) == {other: "s0", infra: "no holder"}, named
        assert leaders(named, url.format("infra")) == {other: "s0", infra: "s1"}, named
    assert leaders("acme/other#7, acme/infra#7") == {other: "s0", infra: "s0"}
    for bare in (7, "7", "#7", "PR #7"):
        assert leaders(bare) == {other: "s0", infra: "s0"}, bare


def test_absent_required_check_is_waiting_not_green(tmp_path):
    """A required name with no check on the head is pending (absent is not green): after the
    limit the PR waits on CI, never `green, not armed`."""
    lone = [pr(30, [ctx("lint", done=at(100))])]
    doc = build(make_board(tmp_path), repos=[repo_doc(lone, required=("test",))])
    [row] = [r for r in doc["rows"] if r["kind"] == "pr"]
    assert row["classes"] == ["waiting on CI"] and row["since"] == at(130)


# --- AC 5 ------------------------------------------------------------------------------------


def test_waits_stories_tickets(tmp_path):
    board = make_board(tmp_path)
    jsonl(
        tmp_path / "board-escalations.jsonl",
        [
            {
                "id": "E2",
                "event": "open",
                "key": "ABC-1",
                "question": "which seam",
                "stage": "advice",
                "waiting_on": "coordinator",
                "since": at(90),
            },
            {"id": "E3", "event": "open", "key": "ABC-1", "stage": "advice", "since": at(80)},
            {"id": "E3", "event": "settle", "outcome": "a", "by": "x"},
        ],
    )
    jsonl(
        tmp_path / "board-transitions.jsonl",
        [
            {"key": "ABC-12", "from": "selected", "to": "in_progress", "ts": at(200)},
            {"key": "ABC-14", "from": "selected", "to": "in_progress", "ts": at(190)},
            {"key": "ABC-13", "from": "in_progress", "to": "in_review", "ts": at(180)},
        ],
    )
    snap = tmp_path / "board-tickets.json"
    snap.write_text(
        json.dumps(snapshot(at(10), {"ABC-12": "In Progress", "ABC-15": "In Progress"}))
    )
    doc = build(board)
    rows = {r["item"]: r for r in doc["rows"]}
    assert rows["alpha-7"]["holder"] == "Coord" and rows["alpha-7"]["since"] == at(170)
    assert rows["beta-3"]["holder"] == "release (no session)"
    assert rows["E2"]["holder"] == "Coord" and "E3" not in rows
    assert rows["ABC-12"]["holder"] == "ABC-12-fix" and rows["ABC-12"]["master"] == "alpha-7"
    assert rows["ABC-14"]["holder"] == "no holder"
    assert rows["ABC-15"]["source"] == "tickets" and rows["ABC-15"]["since"] == "unknown"
    assert "ABC-13" not in rows
    assert doc["rows"][0]["item"] == "ABC-15"  # unknown since first
    assert not [g for g in doc["gaps"] if g.startswith("tickets")]  # control: 10 min, not stale
    snap.write_text(json.dumps(snapshot(at(46), {"ABC-15": "In Progress"})))
    stale = build(board)
    assert f"tickets: stale since {at(46)}" in stale["gaps"]
    assert "ABC-15" not in {r["item"] for r in stale["rows"]}  # no story of a stale snapshot
    snap.unlink()
    doc = build(board)
    assert "tickets: not read (no snapshot)" in doc["gaps"]
    assert "ABC-15" not in {r["item"] for r in doc["rows"]}


def test_a_parked_line_makes_no_wait_and_its_question_stays(tmp_path):
    board = make_board(tmp_path, owner_queue=[question("Q1", 30, session="alpha-7")])
    doc = json.loads(board.read_text())
    for line in doc["sessions"]:
        if line["name"] == "alpha-7":
            line.update(state="parked", waiting_on="human")
    board.write_text(json.dumps(doc))
    rows = {(r["kind"], r["item"]) for r in build(board)["rows"]}
    assert rows == {("wait", "beta-3"), ("question", "Q1")}


# --- AC 11 -----------------------------------------------------------------------------------


def test_one_project(tmp_path):
    acme = make_board(
        tmp_path, owner_queue=[question("Q4", 50), question("Q9", 40, session="z-1", key="ZET-9")]
    )
    zeta = tmp_path / "zeta"
    zeta.mkdir()
    make_board(zeta, project="zeta", owner_queue=[question("Q1", 10, session="z-1")])
    doc = build(acme)
    assert doc["project"] == "acme" and "Project: acme" in doc["header"]
    items = {r["item"] for r in doc["rows"]}
    assert "Q4" in items and "Q9" not in items and "Q1" not in items
    assert doc["attribution"] == "not attributed to acme: 1 question (Q9)"


def test_unread_board_and_repo_are_gaps(tmp_path):
    doc = build(tmp_path / "missing.json", repos=[{"repo": "acme/app", "gap": "gh: down"}])
    assert doc["gaps"] == ["board: not found", "PRs acme/app: not read (gh: down)"]
    assert doc["rows"] == []


def test_more_open_prs_than_read_is_a_gap(tmp_path):
    doc = repo_doc([pr(50, [ctx("test", done=at(5))], armed=True)])
    doc["more"] = True
    out = build(make_board(tmp_path), repos=[doc])
    assert "PRs acme/app: only the oldest 1 open PRs read" in out["gaps"]


# --- done in the ticket system ----------------------------------------------------------------

DAY = 24 * 60


def story_board(tmp_path, moves, stories=None, parked=None, taken=10, **crew):
    """A board whose log moved each key to in_progress `minutes` ago, beside a snapshot."""
    board = make_board(tmp_path)
    jsonl(
        tmp_path / "board-transitions.jsonl",
        [
            {"key": k, "from": "selected", "to": "in_progress", "ts": at(m) if m else None}
            for k, m in moves.items()
        ],
    )
    if stories is not None:
        doc = snapshot(at(taken), stories)
        if parked is not None:
            doc["board"] = {k: {"status": v} for k, v in parked.items()}
        (tmp_path / "board-tickets.json").write_text(json.dumps(doc))
    return open_ends.build(board, None, {**CREW, **crew}, UNTIL)


def stories_of(doc):
    return sorted(r["item"] for r in doc["rows"] if r["kind"] == "story")


def left_out(doc):
    return [h for h in doc["header"] if h.startswith("stories left out")]


def test_a_move_later_than_the_snapshot_stays(tmp_path):
    doc = story_board(tmp_path, {"ABC-1": 5}, stories={"ABC-1": "Done"}, taken=10)
    assert stories_of(doc) == ["ABC-1"] and not left_out(doc)


def test_a_stale_or_missing_snapshot_leaves_the_log(tmp_path):
    moves = {"ABC-1": 90 * DAY, "ABC-2": 90 * DAY}
    for stories, taken in (({"ABC-1": "Done"}, 46), (None, 0)):
        (tmp_path / "board-tickets.json").unlink(missing_ok=True)
        doc = story_board(tmp_path, moves, stories=stories, taken=taken)
        assert stories_of(doc) == ["ABC-1", "ABC-2"] and not left_out(doc)


def test_an_open_or_lately_missing_story_stays(tmp_path):
    """Every open state of the crew, a mapped name, and a key missing for 30 days or less."""
    states = {"states": {"in_review": "Reviewing", "in_test": "In Test"}}
    open_as = {"ABC-1": "In Progress", "ABC-2": "reviewing", "ABC-3": "In Test"}
    open_as |= {"ABC-4": "On Hold", "ABC-5": "Backlog", "ABC-6": "Selected for Development"}
    moves = dict.fromkeys(open_as, 40 * DAY) | {"ABC-7": 30 * DAY, "ABC-8": 60, "ABC-9": None}
    moves["ABC-10"] = 60
    open_as["ABC-10"] = "Blocked"  # a status the crew has not mapped says nothing about "done"
    doc = story_board(tmp_path, moves, stories=open_as, board=states)
    assert stories_of(doc) == sorted(moves) and not left_out(doc)


def test_a_reviewed_story_is_not_in_progress_where_both_share_a_status(tmp_path):
    """And a story the board has none of counts as in progress."""
    shared = {"states": {"in_progress": "Doing", "in_review": "Doing"}}
    board = make_board(tmp_path)
    moves = [{"key": "ABC-1", "from": "in_progress", "to": "in_review", "ts": at(9)}]
    jsonl(tmp_path / "board-transitions.jsonl", moves)
    doc = snapshot(at(5), {"ABC-1": "Doing", "ABC-2": "Doing"})
    (tmp_path / "board-tickets.json").write_text(json.dumps(doc))
    assert stories_of(open_ends.build(board, None, {**CREW, "board": shared}, UNTIL)) == ["ABC-2"]


def test_a_renamed_done_and_closed_are_done_in_any_case(tmp_path):
    moves = {"ABC-1": 60, "ABC-2": 60}
    statuses = {"ABC-1": "shipped", "ABC-2": "CLOSED"}
    doc = story_board(tmp_path, moves, stories=statuses, board={"states": {"done": "Shipped"}})
    assert stories_of(doc) == []


def test_a_day_stamp_starts_in_the_crews_zone(tmp_path):
    """2026-04-01 begins in Berlin at 22:00Z the evening before: before a 23:00Z snapshot."""
    board = make_board(tmp_path)
    move = {"key": "ABC-1", "to": "in_progress", "ts": "2026-04-01"}
    jsonl(tmp_path / "board-transitions.jsonl", [move])
    doc = snapshot("2026-03-31T23:00:00Z", {"ABC-1": "Done"})
    (tmp_path / "board-tickets.json").write_text(json.dumps(doc))
    until = datetime(2026, 3, 31, 23, 10, tzinfo=UTC)
    out = open_ends.build(board, None, CREW, until, zone=ZoneInfo("Europe/Berlin"))
    assert stories_of(out) == []


def test_done_and_long_gone_stories_are_left_out_and_counted(tmp_path):
    moves = {"ABC-1": 60, "ABC-2": 60, "ABC-3": 30 * DAY + 1, "ABC-4": 60}
    doc = story_board(
        tmp_path,
        moves,
        stories={"ABC-1": "Done"},
        parked={"ABC-2": "Closed", "ABC-4": "On Hold"},
    )
    assert stories_of(doc) == ["ABC-4"]
    assert left_out(doc) == ["stories left out, done in the ticket system: 3"]


# --- an answered merge question ---------------------------------------------------------------

USER_MERGE = "user merge: secrets"


def merge_question(qid, minutes, number):
    url = f"https://github.com/acme/app/pull/{number}"
    return question(qid, minutes, cause="merge-go", pr_url=url)


def missing_question(tmp_path, asked, answers, queue=(), numbers=(40,)):
    """The PRs without a merge question after `asked` was posted to the log and `answers` were given."""
    board = make_board(tmp_path, owner_queue=list(queue))
    jsonl(tmp_path / "board-questions.jsonl", [{**q, "outcome": "posted"} for q in asked])
    jsonl(tmp_path / "board-answers.jsonl", [{"ts": at(1), **a} for a in answers])
    prs = [pr(n, [ctx("test")], body=USER_MERGE) for n in numbers]
    rows = [r for r in build(board, repos=[repo_doc(prs)])["rows"] if r["kind"] == "pr"]
    assert [r["holder"] for r in rows] == ["no holder"] * len(numbers)
    return [r["item"].split("#")[-1] for r in rows if MISSING in r["classes"]]


def test_a_merge_question_asked_again_is_not_answered_by_the_old_one(tmp_path):
    old, new = merge_question("Q1", 60, 40), merge_question("Q2", 20, 40)
    said = [{"id": "Q1", "answer": "deny"}]
    assert missing_question(tmp_path, [old, new], said, queue=[new]) == []
    # asked again and withdrawn unanswered: the old answer says nothing about the new ask
    assert missing_question(tmp_path, [old, new], said) == ["40"]


def test_only_a_yes_or_no_answers_a_merge_question(tmp_path):
    asked = [merge_question("Q1", 60, 40), question("Q2", 60)]
    for answers in ([], [{"id": "Q1", "answer": "followup"}], [{"id": "Q2", "answer": "accept"}]):
        assert missing_question(tmp_path, asked, answers) == ["40"], answers


def test_an_answered_merge_question_is_not_missing(tmp_path):
    asked = [merge_question("Q1", 60, 40), merge_question("Q2", 60, 41)]
    answers = [{"id": "Q1", "answer": "accept"}, {"id": "Q2", "answer": "deny"}]
    # one is still on the board, one pruned
    numbers = (40, 41, 42)
    assert missing_question(tmp_path, asked, answers, queue=[asked[0]], numbers=numbers) == ["42"]
