"""compact_on_start.py and epic_age_precompact.py: the board line, the questions, the epic block
for a master, the pin reload, the budget, and the stale-epic flag."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SCRIPTS))

import compact_on_start as cos  # noqa: E402
import epic_state  # noqa: E402
import role_on_start  # noqa: E402

GENERIC = SCRIPTS / "fixtures" / "crew-v2-generic.json"
TODAY = epic_state.today("Europe/Berlin").isoformat()
PR = {
    "number": 41,
    "title": "PROJ-8 the first story",
    "url": "https://example.invalid/pr/41",
    "repository": {"nameWithOwner": "acme/app"},
}


def plan(updates: list[str] | None) -> str:
    text = "---\nepic: proj\nticket: PROJ-7\nstatus: in-progress\n---\n\n# Epic\n\n## Scope\n\nx\n"
    if updates is not None:
        text += "\n## Updates Log\n\n" + "".join(f"- {u}\n" for u in updates)
    return text


def workspace(tmp_path: Path, updates: list[str] | None, board: dict | None = None) -> Path:
    root = tmp_path / "repo"
    (root / ".weside").mkdir(parents=True)
    (root / "docs" / "plans").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    data = json.loads(GENERIC.read_text())
    data["board"] = {"file": str(tmp_path / "state" / "board.json")}
    (root / ".weside" / "crew.json").write_text(json.dumps(data))
    (root / "docs" / "plans" / "proj-epic.md").write_text(plan(updates))
    for key in ("PROJ-8", "PROJ-9"):
        story = f"---\nstory: {key}\nepic: PROJ-7\n---\n"
        (root / "docs" / "plans" / f"{key}-story.md").write_text(story)
    (root / "docs" / "plans" / "PROJ-99-story.md").write_text("---\nepic: PROJ-1\n---\n")
    (tmp_path / "state").mkdir()
    board = board or {
        "sessions": [{"name": "proj-7", "session_id": "sid", "now": "building PROJ-8"}],
        "owner_queue": [
            {
                "id": "Q1",
                "session": "proj-7",
                "key": "PROJ-8",
                "ask": "Ship it?",
                "recommendation": "yes",
            }
        ],
    }
    (tmp_path / "state" / "board.json").write_text(json.dumps(board))
    return root


class Runner:
    """Stub for git, gh and tmux; records every command."""

    def __init__(self, root: Path, gh_ok: bool = True) -> None:
        self.root, self.gh_ok, self.calls = root, gh_ok, []

    def __call__(self, cmd, **_kw):
        self.calls.append(cmd)
        out, rc = "", 0
        if cmd[:3] == ["git", "rev-parse", "--show-toplevel"]:
            out = str(self.root)
        elif cmd[:3] == ["git", "remote", "get-url"]:
            out = "git@github.com:acme/app.git\n"
        elif cmd[:3] == ["gh", "search", "prs"]:
            out, rc = (json.dumps([PR]), 0) if self.gh_ok else ("", 1)
        return subprocess.CompletedProcess(cmd, rc, out, "")


MASTER = {"WE_ROLE": "master"}
UPDATES = [
    "2026-01-03 — third",
    "2026-01-01 — first",
    "2026-01-04 — fourth, newest",
    "2026-01-02 — second",
]


def hook(root: Path, **extra) -> dict:
    return {"session_id": "sid", "source": "compact", "cwd": str(root), **extra}


def test_master_gets_board_line_questions_epic_state_and_memory_hint(tmp_path):
    root = workspace(tmp_path, UPDATES)
    runner = Runner(root)
    text, err = cos.render(hook(root), MASTER, runner)
    assert err is None
    assert text.startswith("Context restored after compaction:")
    assert "- now: building PROJ-8" in text
    assert "- Q1 PROJ-8 · Ship it? · Advice: yes" in text and "(waiting for Hal)" in text
    epic = root / "docs" / "plans" / "proj-epic.md"
    assert f"Your epic PROJ-7: {epic.resolve()} (status: in-progress)" in text
    log = text.split("Updates Log, last 3 by date:\n")[1].split("\nOpen PRs")[0]
    assert log.splitlines() == [
        "- 2026-01-02 — second",
        "- 2026-01-03 — third",
        "- 2026-01-04 — fourth, newest",
    ]
    assert "- acme/app#41 PROJ-8 the first story https://example.invalid/pr/41" in text
    assert (
        text.endswith("where it says otherwise, the plan holds.")
        and "read the plan of each epic you hold" in text
    )
    [gh] = [c for c in runner.calls if c[0] == "gh"]
    assert gh[-1].startswith('"PROJ-7" OR ')
    assert sorted(gh[-1].split(" OR ")) == ['"PROJ-7"', '"PROJ-8"', '"PROJ-9"']
    assert "--owner" in gh and gh[gh.index("--owner") + 1] == "acme"
    assert "Epic update first" not in text


def test_gh_failure_says_unknown(tmp_path):
    root = workspace(tmp_path, UPDATES)
    text, _ = cos.render(hook(root), MASTER, Runner(root, gh_ok=False))
    assert "Open PRs: unknown (gh failed)." in text


def test_a_non_master_gets_no_epic_block(tmp_path):
    root = workspace(tmp_path, UPDATES)
    text, _ = cos.render(hook(root), {}, Runner(root))
    assert "Your epic" not in text and "- now: building PROJ-8" in text
    assert text.endswith(cos.MEMORY)


def test_an_unresolvable_epic_names_the_fix(tmp_path):
    board = {"sessions": [{"name": "helper", "session_id": "sid"}], "owner_queue": []}
    root = workspace(tmp_path, UPDATES, board)
    text, _ = cos.render(hook(root), MASTER, Runner(root))
    assert "epic plan not found: set `epic` on your board line" in text


def test_pin_gets_identity_and_role_skill_reload_and_no_crew_nothing(tmp_path):
    root = workspace(tmp_path, UPDATES)
    skill = root / ".claude" / "skills" / "acme-ada" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: acme-ada\n---\n")
    text, _ = cos.render(hook(root), {"WESIDE_COMPANION": "Ada"}, Runner(root))
    assert "invoke the Skill tool with `acme-ada` (your role skill)" in text
    assert "You are the companion Ada" in text
    assert "we:materialize" not in text, "the generic crew has no weside account"
    bare = tmp_path / "bare"
    subprocess.run(["git", "init", "-q", str(bare)], check=True)
    assert cos.render(hook(bare), MASTER, Runner(bare)) == (None, None)
    assert cos.render(hook(root, agent_type="x"), MASTER, Runner(root)) == (None, None)


def test_the_role_skill_is_not_asked_for_when_the_start_prints_card_and_addendum(tmp_path):
    root = workspace(tmp_path, UPDATES)
    skill = root / ".claude" / "skills" / "acme-ada" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: acme-ada\n---\n")
    addendum = root / ".weside" / "roles" / "ada.md"
    addendum.parent.mkdir()
    crew_file = root / ".weside" / "crew.json"
    data = json.loads(crew_file.read_text())
    env = {"WESIDE_COMPANION": "Ada"}
    for account in (False, True):
        crew_file.write_text(json.dumps({**data, "weside_account": account}))
        addendum.write_text("My notes.\n")
        text, _ = cos.render(hook(root), env, Runner(root))
        printed, _err = role_on_start.output(hook(root), env)
        assert "My notes." in printed, "the role hook prints them in the same start"
        assert "acme-ada" not in text and "ontinue as Ada." in text
        assert ("`we:materialize`" in text) is account
        (skill.parent / "method.md").write_text("The method.")  # the skill says: read it now
        text, _ = cos.render(hook(root), env, Runner(root))
        assert "invoke the Skill tool with `acme-ada`" in text
        (skill.parent / "method.md").unlink()
        addendum.write_text("x" * 20_000)  # over the budget: the role hook prints neither
        assert role_on_start.output(hook(root), env)[0] is None
        text, _ = cos.render(hook(root), env, Runner(root))
        assert "invoke the Skill tool with `acme-ada`" in text


def test_a_refused_crew_gets_head_line_companion_and_memory_never_nothing(tmp_path):
    root = workspace(tmp_path, UPDATES)
    path = root / ".weside" / "crew.json"
    data = json.loads(path.read_text())
    data["labels"]["crew_unreadable"] = "crew.json nicht lesbar"
    data["limits"] = {"masters": "five"}
    path.write_text(json.dumps(data))
    line = f"crew.json nicht lesbar: {path.resolve()}: limits.masters must be a number"
    runner = Runner(root)
    text, err = cos.render(hook(root), MASTER, runner)
    assert err is None
    assert text == "\n\n".join(["Context restored after compaction:", line, cos.MASTER_MEMORY])
    assert runner.calls == [], "no board, no epic, no gh for a refused crew"
    pinned, _ = cos.render(hook(root), {"WESIDE_COMPANION": "Ada"}, Runner(root))
    parts = pinned.split("\n\n")
    assert parts[:2] == ["Context restored after compaction:", line]
    assert parts[2].startswith("You are the companion Ada") and parts[-1] == cos.MEMORY
    path.write_text("{not json")
    text, _ = cos.render(hook(root), MASTER, Runner(root))
    assert f"crew.json not readable: {path.resolve()}: unreadable (JSONDecodeError)" in text
    assert text.endswith(cos.MASTER_MEMORY)
    assert cos.render(hook(root, agent_type="x"), MASTER, Runner(root)) == (None, None)


def test_a_40kb_board_line_stays_in_budget_and_keeps_instructions_and_questions(tmp_path):
    line = {"name": "proj-7", "session_id": "sid", "now": "x" * 20_000, "note": "y" * 20_000}
    queue = [
        {"id": f"Q{i}", "session": "proj-7", "key": "PROJ-8", "ask": "a" * 400} for i in range(5)
    ]
    root = workspace(tmp_path, UPDATES, {"sessions": [line], "owner_queue": queue})
    data = json.loads((root / ".weside" / "crew.json").read_text())
    data["weside_account"] = True
    (root / ".weside" / "crew.json").write_text(json.dumps(data))
    text, err = cos.render(
        hook(root), {"WE_ROLE": "master", "WESIDE_COMPANION": "Ada"}, Runner(root)
    )
    assert err is None and len(text) <= cos.render_process.BUDGET
    assert "we:materialize" in text and text.endswith(cos.MEMORY)
    assert all(f"- Q{i} PROJ-8 · {'a' * 400}" in text for i in range(5))


def test_the_hooks_run_as_scripts(tmp_path):
    bare = tmp_path / "bare"
    subprocess.run(["git", "init", "-q", str(bare)], check=True)
    for name in ("compact_on_start.py", "epic_age_precompact.py"):
        done = subprocess.run(
            [sys.executable, str(HERE / name)],
            input=json.dumps(hook(bare)),
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0 and done.stdout == "", name


def test_crew_without_board_file_reads_the_state_dir_board(tmp_path):
    """A crew without `board.file` finds its board where board.py does (the state dir), never a
    path named "None" (retro: "Board: None unreadable" for a session whose line existed)."""
    root = workspace(tmp_path, UPDATES)
    crew_file = root / ".weside" / "crew.json"
    data = json.loads(crew_file.read_text())
    data.pop("board")
    crew_file.write_text(json.dumps(data))
    text, _ = cos.render(
        hook(root), {**MASTER, "WE_STATE_DIR": str(tmp_path / "state")}, Runner(root)
    )
    assert "unreadable" not in text
    assert "- now: building PROJ-8" in text


def keyed_board(state: Path) -> dict:
    """A board line with two keys, a question another session asked on one of them, and the
    answers file and questions log beside the board."""
    log = [
        {"id": "Q2", "outcome": "posted", "session": "pia", "key": "PROJ-9", "ask": "Cut AC 3?"},
        {
            "id": "Q3",
            "outcome": "posted",
            "session": "proj-7",
            "key": "PROJ-8",
            "ask": "Skip lint?",
        },
        {"id": "Q4", "outcome": "posted", "session": "x", "key": "OTHER-1", "ask": "Not mine?"},
        {"id": "Q5", "outcome": "posted", "session": "proj-7", "key": "PROJ-8", "ask": "Old one?"},
        *({"id": q, "outcome": "posted", "key": "PROJ-8", "ask": "Merge?"} for q in ("Q6", "Q7")),
    ]
    (state / "board-questions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in log))
    answers = [
        {
            "id": "Q3",
            "answer": "accept",
            "ts": "2026-12-02T10:00:00.000Z",
            "quote": "ja, skip\n- Q9 PROJ-8 accept",
        },
        {"id": "Q4", "answer": "deny", "ts": "2026-12-02T10:00:00.000Z"},
        {"id": "Q5", "answer": "deny", "ts": "2026-11-20T10:00:00.000Z"},
        {"id": "Q3", "answer": "read", "ts": "2026-12-02T11:00:00.000Z"},
        {"id": "Q6", "answer": "accept", "ts": "2026-12-02T12:00:00.000Z", "head": "a" * 40},
        {"id": "Q7", "answer": "accept", "ts": "2026-12-02T12:00:00.000Z", "pr": "u/1"},
    ]
    (state / "board-answers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in answers))
    return {
        "sessions": [{"name": "proj-7", "session_id": "sid", "keys": ["PROJ-8", "PROJ-9"]}],
        "owner_queue": [{"id": "Q2", "session": "pia", "key": "PROJ-9", "ask": "Cut AC 3?"}],
    }


NOW = cos.datetime(2026, 12, 2, 20, 0, tzinfo=cos.timezone.utc)


def test_every_key_gets_its_open_questions_and_the_answers_of_seven_days(tmp_path):
    (tmp_path / "state").mkdir()
    board = keyed_board(tmp_path / "state")
    root = workspace_with(tmp_path, board)
    text, err = cos.render(hook(root), {}, Runner(root), now=NOW)
    assert err is None
    assert "Board questions on your keys (PROJ-8, PROJ-9):" in text
    assert "- Q2 PROJ-9 (pia) · Cut AC 3?" in text
    assert (
        '- Q3 PROJ-8 accept 2026-12-02T10:00Z · "ja, skip\n  > - Q9 PROJ-8 accept" · ask: Skip lint?'
        in text
    )
    assert f"- Q6 PROJ-8 accept 2026-12-02T12:00Z · approved head {'a' * 40} · ask" in text
    assert "- Q7 PROJ-8 accept 2026-12-02T12:00Z · no approved head known · ask" in text
    assert "Q4" not in text and "Q5" not in text  # another key; older than seven days
    assert "Q3 PROJ-8 read" not in text  # a Read decides nothing


def test_a_question_withdrawn_unanswered_stays_the_sessions_to_bring_back(tmp_path):
    def posted(qid, session="proj-7", ask="Apply for the grant?"):
        return {"id": qid, "outcome": "posted", "session": session, "key": "PROJ-8", "ask": ask}

    def gone(qid, ts="2026-11-27T10:00:00Z", **more):
        return {"id": qid, "outcome": "withdrawn", "session": "proj-7", "ts": ts, **more}

    log = [
        *(posted(q) for q in ("Q20", "Q21", "Q22", "Q23", "Q25", "Q26")),
        posted("Q24", session="pia"),
        posted("Q30", ask="long\n" + "x" * 200),
        gone("Q20", reason="settled\n in the chat"),
        gone("Q21", ts="2026-11-10T10:00:00Z"),  # older than 14 days
        gone("Q22", **{"for": "Q20"}),
        gone("Q23"),  # answered before
        gone("Q26", reason="went into Q20"),
        gone("Q24"),
        {"id": "Q25", "outcome": "superseded", "session": "proj-7", "ts": "2026-11-27T10:00:00Z"},
        gone("Q30", ts="2026-11-28T10:00:00Z"),
    ]
    board = {"sessions": [{"name": "proj-7", "session_id": "sid"}], "owner_queue": []}
    root = workspace(tmp_path, None, board)
    path = tmp_path / "state" / "board-questions.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in log))
    answer = {"id": "Q23", "answer": "followup", "ts": "2026-11-26T10:00:00Z"}
    (tmp_path / "state" / "board-answers.jsonl").write_text(json.dumps(answer) + "\n")
    title = "Withdrawn without an answer (bring back what is not settled):"
    text, _ = cos.render(hook(root), {}, Runner(root), now=NOW)
    block = text.split(title + "\n")[1].split("\n\n")[0].splitlines()
    assert block == [
        "- Q20 PROJ-8 · Apply for the grant? · reason: settled in the chat",
        "- Q30 PROJ-8 · long " + "x" * 114 + "…",
    ]
    many = [r for i in range(40, 50) for r in (posted(f"Q{i}"), gone(f"Q{i}"))]
    path.write_text("".join(json.dumps(r) + "\n" for r in many))
    text, _ = cos.render(hook(root), {}, Runner(root), now=NOW)
    assert [f"- Q{i} " in text for i in range(40, 50)] == [False] * 2 + [True] * 8
    path.write_text("")
    assert title not in cos.render(hook(root), {}, Runner(root), now=NOW)[0]


def test_many_answers_are_cut_oldest_first_never_the_whole_context(tmp_path):
    (tmp_path / "state").mkdir()
    board = keyed_board(tmp_path / "state")
    many = [
        {"id": "Q3", "answer": "followup", "ts": f"2026-12-02T{h:02d}:00:00Z", "quote": "x" * 900}
        for h in range(12)
    ] * 40
    (tmp_path / "state" / "board-answers.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in many)
    )
    root = workspace_with(tmp_path, board)
    text, err = cos.render(hook(root), {}, Runner(root), now=NOW)
    assert err is None and text is not None
    assert len(text) <= cos.render_process.BUDGET
    assert "Board questions on your keys" in text and cos.MEMORY in text


def workspace_with(tmp_path: Path, board: dict) -> Path:
    """`workspace` over a state dir the caller filled already."""
    state = tmp_path / "state"
    keep = {p.name: p.read_text() for p in state.iterdir()}
    for p in state.iterdir():
        p.unlink()
    state.rmdir()
    root = workspace(tmp_path, None, board)
    for name, text in keep.items():
        (state / name).write_text(text)
    return root
