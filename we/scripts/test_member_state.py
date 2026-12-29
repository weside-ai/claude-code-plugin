"""The state text: what is kept, whose it is, and when its session hears that it is stale.

`board.py state-text` and `set` run in process against a scratch crew; the collector that reads the
file is the real one (`command_center/crew_document.py`). Everything lies below `tmp_path`.
"""

from __future__ import annotations

import io
import json
import os
import socket
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "command_center"))
import board  # noqa: E402
import member_state as ms  # noqa: E402
from test_crew_document import World, items  # noqa: E402

T0 = datetime(2026, 11, 3, 14, 10, tzinfo=timezone.utc)
LISTING = board._agent_rows  # the real one, before a fixture replaces it
CREW = {
    "version": 2,
    "roles": {"coordinator": "ada"},
    "members": {"ada": {"name": "Ada"}, "bo": {"name": "Bo"}},
}
TEXT = "With the owner: Q1, the banner\nStance: ship it\nWhy: it is small\nNext: none"


def later(minutes=0, seconds=0):
    return T0 + timedelta(minutes=minutes, seconds=seconds)


def iso(at):
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


class Crew:
    """A repo with a crew and a circle, its state directory, and sessions bound to companions."""

    def __init__(self, tmp: Path, monkeypatch):
        self.tmp, self.patch = tmp, monkeypatch
        self.repo, self.state, self.bindings = tmp / "app", tmp / "state", tmp / "sessions"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / ".weside").mkdir()
        self.config(weside={"circle_id": 5})
        self.crew(CREW)
        for folder in (self.state, self.bindings, tmp / "home"):
            folder.mkdir()
        self.lines: list = []
        self.queue: list = []
        self.lay()
        self.agents: list = []
        monkeypatch.setattr(board, "_agent_rows", lambda *_a: self.agents)
        monkeypatch.setenv("HOME", str(tmp / "home"))
        monkeypatch.setenv("WE_STATE_DIR", str(self.state))
        monkeypatch.setenv("WE_SESSION_DIR", str(self.bindings))
        monkeypatch.setenv("TZ", "UTC")
        monkeypatch.delenv("WE_ROLE", raising=False)
        monkeypatch.chdir(self.repo)
        self.be("sid-ada", "Ada")

    def config(self, **block):
        (self.repo / ".weside" / "config.json").write_text(json.dumps(block))

    def crew(self, data):
        (self.repo / ".weside" / "crew.json").write_text(json.dumps(data))

    def lay(self):
        doc = {"sessions": self.lines, "owner_queue": self.queue}
        (self.state / "board.json").write_text(json.dumps(doc))

    def be(self, sid, companion=None, pin=None):
        """This session from now on, as `claude agents` lists it."""
        self.patch.setenv("CLAUDE_CODE_SESSION_ID", sid)
        self.patch.setenv("WESIDE_COMPANION", pin if pin is not None else companion or "")
        self.agents.append(
            {"name": companion or sid, "sessionId": sid, "pid": 1, "cwd": str(self.repo)}
        )
        if companion:
            (self.bindings / f"{sid}.json").write_text(json.dumps({"companion": companion}))

    def write(self, text=TEXT, at=T0):
        path = self.tmp / "text.md"
        path.write_text(text, encoding="utf-8")
        return board.main(["state-text", "--text-file", str(path)], now=at)

    def kept(self, member="ada"):
        path = self.state / "member-state" / f"{member}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def row(self, kind, at, **row):
        with (self.state / f"board-{kind}.jsonl").open("a") as fh:
            fh.write(json.dumps({"ts": iso(at), **row}) + "\n")

    def asked(self, qid, at, session="Ada", **more):
        self.row("questions", at, id=qid, outcome="posted", session=session, **more)

    def input(self, at, sid="sid-ada"):
        return ms.on_prompt(self.repo, sid, at)

    def log(self):
        path = self.state / "member-state" / "log.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture
def crew(tmp_path, monkeypatch):
    return Crew(tmp_path, monkeypatch)


# --- what is kept: AC 1 and 2 -------------------------------------------------------------------


def test_the_verb_keeps_the_text_with_its_time_and_the_same_words_make_a_new_one(crew, capsys):
    assert crew.write() == 0
    assert crew.kept() == {
        "text": TEXT,
        "written_at": iso(T0),
        "session_id": "sid-ada",
        "checkout": str(crew.repo),
    }
    path = crew.state / "member-state" / "ada.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "banner" not in capsys.readouterr().out, "the text does not come back into the session"
    assert crew.write(at=later(5)) == 0
    assert crew.kept()["written_at"] == iso(later(5))


def test_the_text_comes_from_stdin_and_without_one_the_verb_prints_the_form(
    crew, capsys, monkeypatch
):
    assert board.main(["state-text"], now=T0) == 0
    form = capsys.readouterr().out
    assert [x.split(":")[0] for x in form.splitlines()] == [
        "With the owner",
        "Stance",
        "Why",
        "Next",
    ]
    assert "also what was decided or settled since the last text" in form
    assert crew.kept() is None
    monkeypatch.setattr(sys, "stdin", io.StringIO(TEXT))
    assert board.main(["state-text", "--text-file", "-"], now=T0) == 0
    assert crew.kept()["text"] == TEXT


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (TEXT + "x" * (3001 - len(TEXT)), "3001 characters"),
        (TEXT.replace("Why: it is small\n", ""), "`Why:`"),
        (TEXT.replace("it is small", " "), "empty: Why"),
        (ms.FORM, "empty: With the owner, Stance, Why, Next"),
        (
            "Stance: ship it\nWith the owner: none\nWhy: it is small\nNext: none",
            "in this order",
        ),
        ("words before\n" + TEXT, "nothing before them"),
    ],
)
def test_a_refused_text_says_why_and_the_old_one_stays(crew, capsys, text, reason):
    crew.write()
    before = crew.kept()
    assert crew.write(text, at=later(5)) == 1
    err = capsys.readouterr().err
    assert reason in err and "the old text stays" in err
    assert "xxxx" not in err and "words before" not in err
    assert crew.kept() == before


def test_a_text_of_exactly_the_limit_is_kept(crew):
    assert crew.write(TEXT + "x" * (3000 - len(TEXT))) == 0
    assert len(crew.kept()["text"]) == 3000


def test_a_secret_is_kept_in_no_file_and_named_by_its_kind(crew, capsys):
    secrets = "ghp_" + "c" * 36, "someone@example.org"
    assert crew.write(TEXT.replace("it is small", " and ".join(secrets))) == 0
    out = capsys.readouterr()
    assert "a GitHub token, an e-mail address" in out.err
    written = "".join(p.read_text() for p in crew.state.rglob("*") if p.is_file())
    for secret in secrets:
        assert secret not in written + out.out + out.err
    assert "Why: [REDACTED] and [REDACTED]" in crew.kept()["text"]


@pytest.mark.parametrize("who", ["unbound", "a stranger", "another pin"])
def test_only_a_bound_member_writes(crew, capsys, who):
    crew.write()
    before = crew.kept()
    if who == "unbound":
        crew.be("sid-worker")
    elif who == "a stranger":
        crew.be("sid-zed", "Zed", pin="")
    else:
        crew.be("sid-x", "Ada", pin="Bo")
    assert crew.write(TEXT + " more", at=later(5)) == 1
    assert "refused" in capsys.readouterr().err
    assert crew.kept() == before and crew.kept("bo") is None


def test_each_member_has_its_own_text_and_the_next_session_overwrites_only_that(crew):
    """AC 2, and no text of one member under another's name."""
    crew.write()
    crew.be("sid-bo", "Bo")
    crew.write(TEXT.replace("banner", "footer"), at=later(1))
    crew.be("sid-ada-2", "Ada")
    crew.write(TEXT.replace("banner", "header"), at=later(2))
    assert "footer" in crew.kept("bo")["text"]
    assert (crew.kept()["session_id"], "header" in crew.kept()["text"]) == ("sid-ada-2", True)


def test_a_name_two_members_share_is_nobodys(crew):
    crew.crew({**CREW, "members": {"ada": {"name": "Ada"}, "ada2": {"name": "ada"}}})
    assert crew.write() == 1
    assert not (crew.state / "member-state").exists()


def test_another_crews_text_in_a_shared_state_directory_stays_and_is_not_named(crew, capsys):
    crew.write()
    crew.asked("Q1", later(1))
    before = crew.kept()
    second = crew.tmp / "second"
    (second / ".git").mkdir(parents=True)
    (second / ".weside").mkdir()
    other = {**CREW, "board": {"file": str(second / "board.json")}}  # but no `state_dir`
    (second / ".weside" / "crew.json").write_text(json.dumps(other))
    (second / ".weside" / "config.json").write_text(json.dumps({"weside": {"circle_id": 6}}))
    (second / "board.json").write_text('{"sessions": [], "owner_queue": []}')
    row = {"ts": iso(later(2)), "id": "Q9", "outcome": "posted", "session": "Ada"}
    (second / "board-questions.jsonl").write_text(json.dumps(row) + "\n")
    crew.agents.clear()
    crew.patch.chdir(second)
    crew.agents.append({"name": "Ada", "sessionId": "sid-ada", "pid": 1, "cwd": str(second)})
    assert crew.write(TEXT + " more", at=later(2)) == 1
    assert "another crew's member `ada`" in capsys.readouterr().err
    assert crew.kept() == before
    assert ms.on_prompt(second, "sid-ada", later(3)) is None
    assert "Q1 asked" in crew.input(later(4)), "the first crew still hears of its own"


def test_a_worktree_and_another_repo_of_the_crew_are_not_another_crew(crew):
    git_dir = crew.repo / ".git" / "worktrees" / "b"
    git_dir.mkdir(parents=True)
    tree, site = crew.tmp / "app-b", crew.tmp / "site"
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {git_dir}")
    (site / ".git").mkdir(parents=True)
    (site / ".weside").mkdir()
    pointer = {"crew": "../app/.weside/crew.json", "weside": {"circle_id": 6}}
    (site / ".weside" / "config.json").write_text(json.dumps(pointer))
    for minute, place in enumerate((crew.repo, tree, site, crew.repo)):
        crew.agents[:] = [{"name": "Ada", "sessionId": "sid-ada", "pid": 1, "cwd": str(place)}]
        assert crew.write(at=later(minute)) == 0, place
        assert crew.kept()["written_at"] == iso(later(minute))


def test_the_text_outlives_the_board_line(crew):
    crew.lines = [{"name": "Ada", "session_id": "sid-ada", "state": "parked"}]
    crew.lay()
    crew.write()
    assert board.main(["remove", "--reason", "done"], now=later(1)) == 0
    assert crew.kept()["text"] == TEXT


def test_the_collector_sends_the_text_for_the_circle_it_was_written_in(tmp_path, monkeypatch):
    """The seam to the machine's sender, whose reader is on main: the real verb, the real reader."""
    world = World(tmp_path / "w")
    for name, value in (("HOME", world.home), ("WE_STATE_DIR", world.state)):
        monkeypatch.setenv(name, str(value))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(world.home / ".claude"))
    monkeypatch.setenv("WE_SESSION_DIR", str(tmp_path / "sessions"))
    (tmp_path / "sessions").mkdir()
    (tmp_path / "sessions" / "sid-Ada.json").write_text(json.dumps({"companion": "Ada"}))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sid-Ada")
    monkeypatch.setenv("WESIDE_COMPANION", "Ada")
    world.session("Ada", world.site)  # the session works in circle 6, its shell stands in circle 5
    monkeypatch.setattr(board, "_agent_rows", lambda *_a: world.agents)
    monkeypatch.chdir(world.app)
    path = tmp_path / "text.md"
    path.write_text(TEXT)
    assert board.main(["state-text", "--text-file", str(path)], now=T0) == 0
    docs = world.write()
    assert not items(docs[5], "member_state")
    [item] = items(docs[6], "member_state").values()
    assert (item["key"], item["text"]) == ("ada", {"state_text": TEXT})
    assert item["facts"] == {"name": "Ada", "written_by": "sid-Ada"}
    assert item["written_at"] == iso(T0)


# --- a repo of the crew that names no circle ----------------------------------------------------


class Keyless:
    """The collector's `World` with `site`, a repo of the crew, naming no circle; Ada works there."""

    def __init__(self, tmp_path, monkeypatch):
        self.world = world = World(tmp_path / "w")
        self.tmp, self.patch = tmp_path, monkeypatch
        for name, value in (("HOME", world.home), ("WE_STATE_DIR", world.state)):
            monkeypatch.setenv(name, str(value))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(world.home / ".claude"))
        monkeypatch.setenv("WE_SESSION_DIR", str(tmp_path / "sessions"))
        (tmp_path / "sessions").mkdir()
        (tmp_path / "sessions" / "sid-Ada.json").write_text(json.dumps({"companion": "Ada"}))
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sid-Ada")
        monkeypatch.setenv("WESIDE_COMPANION", "Ada")
        self.config({"crew": "../app/.weside/crew.json"})
        world.session("Ada", world.site, {"now": "says so"})
        monkeypatch.setattr(board, "_agent_rows", lambda *_a: world.agents)
        monkeypatch.chdir(world.app)

    def config(self, doc):
        (self.world.site / ".weside" / "config.json").write_text(json.dumps(doc))

    def write(self, text=TEXT, at=T0):
        self.world.lay()
        (self.tmp / "text.md").write_text(text)
        return board.main(["state-text", "--text-file", str(self.tmp / "text.md")], now=at)

    def texts(self):
        docs = self.world.write()
        return {
            n: [i["text"]["state_text"] for i in items(d, "member_state").values()]
            for n, d in docs.items()
        }


@pytest.fixture
def keyless(tmp_path, monkeypatch):
    return Keyless(tmp_path, monkeypatch)


def test_the_text_goes_to_the_crew_files_circle_and_nothing_else_does(keyless, capsys):
    keyless.world.ask("Q1", session="Ada", checkout=str(keyless.world.site))
    assert keyless.write() == 0
    assert "not sent" not in capsys.readouterr().err
    docs = keyless.world.write()
    assert [i["text"] for i in items(docs[5], "member_state").values()] == [{"state_text": TEXT}]
    assert list(docs) == [5]
    assert not items(docs[5], "session") and not items(docs[5], "question")
    assert "says so" not in json.dumps(docs[5])


def test_a_repo_that_names_its_own_circle_keeps_it(keyless):
    keyless.config({"crew": "../app/.weside/crew.json", "weside": {"circle_id": 6}})
    keyless.write()
    assert keyless.texts() == {5: [], 6: [TEXT]}


@pytest.mark.parametrize("broken", ["text", "0", "-1", "true", "half", "gone"])
def test_a_doubt_sends_nothing_new_and_what_was_sent_stays(keyless, broken):
    keyless.write()
    assert keyless.texts()[5] == [TEXT]
    keyless.write(TEXT + " more", at=later(1))
    site = keyless.world.site
    if broken == "gone":
        site.rename(site.with_name("moved-away"))
    else:
        value = {"text": '"5"', "0": "0", "-1": "-1", "true": "true", "half": "5"}[broken]
        tail = "" if broken == "half" else "}"
        (site / ".weside" / "config.json").write_text(
            f'{{"crew": "../app/.weside/crew.json", "weside": {{"circle_id": {value}}}{tail}'
        )
    assert keyless.texts()[5] == [TEXT]


@pytest.mark.parametrize(
    ("where", "why"),
    [("another crew", "belongs to another crew"), ("no crew circle", "names a circle")],
)
def test_the_verb_says_why_a_text_stays_here(keyless, capsys, where, why):
    world = keyless.world
    if where == "another crew":
        other = {
            "version": 2,
            "roles": {"coordinator": "ada"},
            "members": {"ada": {"name": "Ada"}},
        }
        (world.other / ".weside" / "crew.json").write_text(json.dumps(other))
        keyless.write()
        world.agents[0]["cwd"] = str(world.other)
    else:
        (world.app / ".weside" / "config.json").write_text("{}")
    capsys.readouterr()
    keyless.write(TEXT + " more", at=later(1))
    err = capsys.readouterr().err
    if where == "another crew":
        assert "another crew" in err
        assert TEXT + " more" not in str(keyless.texts())
    else:
        assert why in err
        assert keyless.texts() == {}


def test_a_member_of_two_crews_is_told_why(keyless, capsys):
    """Two crews, one state directory: the second write is refused and names the reason."""
    keyless.write()
    world = keyless.world
    other = {"version": 2, "roles": {"coordinator": "ada"}, "members": {"ada": {"name": "Ada"}}}
    (world.other / ".weside" / "crew.json").write_text(json.dumps(other))
    world.agents[0]["cwd"] = str(world.other)
    assert keyless.write(TEXT + " more", at=later(1)) == 1
    assert "another crew's member `ada`" in capsys.readouterr().err


def test_the_reminder_speaks_in_a_repo_without_a_circle(keyless):
    keyless.write()
    row = {"ts": iso(later(1)), "id": "Q1", "outcome": "posted", "session": "Ada"}
    (keyless.world.state / "board-questions.jsonl").write_text(json.dumps(row) + "\n")
    assert "Q1 asked" in ms.on_prompt(keyless.world.site, "sid-Ada", later(2))


# --- a session only its own profile lists -------------------------------------------------------


@pytest.fixture
def profiled(crew, monkeypatch):
    """The default listing is empty; a profile of its own lists Ada's session."""
    folder = crew.tmp / "home" / ".local/share/claude-swap/sessions" / "1-a"
    folder.mkdir(parents=True)
    row = {**crew.agents[0], "status": "busy", "pid": os.getpid()}
    monkeypatch.setattr(board, "_agent_rows", LISTING)
    monkeypatch.setattr(board.wl, "sessions", list)
    monkeypatch.setattr(board.wl, "profile_rows", lambda _f: [row], raising=False)
    crew.lines = [{"name": "Ada", "session_id": "sid-old", "cwd": str(crew.repo)}]
    crew.lay()
    return crew


def line(crew):
    return json.loads((crew.state / "board.json").read_text())["sessions"][0]


def test_state_text_finds_a_session_of_its_own_profile(profiled):
    assert profiled.write() == 0
    assert profiled.kept()["checkout"] == str(profiled.repo.resolve())


def test_set_finds_it_and_renews_the_old_id(profiled):
    assert board.main(["set", "session_id=self", "now=here"], now=T0) == 0
    assert line(profiled)["session_id"] == "sid-ada"


def test_ask_finds_it(profiled):
    assert board._listed()[0]["sessionId"] == "sid-ada"
    assert board.own_session_name(verb="ask") == ("Ada", "sid-ada")


# --- when it is stale: AC 10 --------------------------------------------------------------------


def test_a_question_makes_it_stale_once_until_the_next_text(crew):
    crew.write()
    assert crew.input(later(1)) is None
    crew.asked("Q1", later(2))
    assert crew.input(later(3)) == "weside: your state text is from 14:10; since then: Q1 asked"
    crew.asked("Q2", later(4))
    assert crew.input(later(5)) is None, "not at every input, and not once per change"
    crew.write(at=later(6))
    assert crew.input(later(7)) is None, "the new text knows both"
    crew.row("answers", later(8), id="Q1", answer="accept", session="Bo")
    assert crew.input(later(9)) == "weside: your state text is from 14:16; since then: Q1 answered"


def test_what_counts_as_an_event_and_whose(crew):
    crew.lines = [
        {"name": "Ada", "session_id": "sid-ada", "keys": ["AB-3"]},
        {"name": "Bo", "session_id": "sid-bo", "keys": ["AB-4"]},
    ]
    crew.lay()
    crew.asked("Q1", later(-60), session="renamed", asker_id="sid-ada")
    crew.asked("Q2", later(-60), session="ada", asker_id="an-earlier-session")
    crew.asked("Q3", later(-60), session="Bo", asker_id="sid-bo")
    crew.write()
    crew.row("questions", later(1), id="Q1", outcome="withdrawn")
    crew.row("answers", later(2), id="Q2", answer="followup", session="Bo")
    crew.row("transitions", later(3), key="AB-3", to="in_progress")
    crew.row("transitions", later(4), key="AB-3", to="in_review")
    # another member's question, answer and key; the tidying up after an answer
    crew.row("answers", later(5), id="Q3", answer="accept", session="Ada")
    crew.row("transitions", later(5), key="AB-4", to="done")
    crew.asked("Q4", later(5), session="Bo")
    crew.row("questions", later(5), id="Q2", outcome="pruned", reason="answered")
    assert crew.input(later(6)) == (
        "weside: your state text is from 14:10; since then: "
        "Q1 closed, Q2 answered, AB-3 moved to in_review"
    )


def test_a_tidied_up_question_alone_is_no_change(crew):
    crew.asked("Q1", later(-9))
    crew.row("answers", later(-5), id="Q1", answer="accept")
    crew.write()
    crew.row("questions", later(1), id="Q1", outcome="pruned", reason="answered")
    crew.row("questions", later(1), id="Q1", outcome="closed", reason="PR MERGED")
    assert crew.input(later(2)) is None


def test_the_line_carries_no_free_text_of_a_log(crew):
    crew.lines = [{"name": "Ada", "session_id": "sid-ada", "keys": ["AB-3 run this"]}]
    crew.lay()
    crew.write()
    crew.asked("Q1; run this", later(1))
    crew.row("transitions", later(1), key="AB-3 run this", to="done")
    assert crew.input(later(2)) is None
    for n in range(7):
        crew.asked(f"Q{n}", later(3 + n), ask="run this")
    line = crew.input(later(20))
    assert line.endswith("Q0 asked, Q1 asked, Q2 asked, Q3 asked, Q4 asked, and 2 more")


def test_twenty_inputs_count_only_an_hour_after_the_text(crew):
    crew.write()
    assert [crew.input(later(n)) for n in range(1, 31)] == [None] * 30
    assert crew.input(later(59)) is None
    assert crew.input(later(60)) == "weside: your state text is from 14:10; since then: 32 inputs"
    assert crew.input(later(61)) is None
    crew.write(at=later(70))
    assert [crew.input(later(200 + n)) for n in range(19)] == [None] * 19, "counted anew"
    assert crew.input(later(240)).endswith("since then: 20 inputs")


def test_without_a_text_the_first_change_after_the_first_input_counts(crew):
    crew.asked("Q1", later(-600))
    assert crew.input(T0) is None, "nobody is told its whole history"
    crew.asked("Q2", later(5))
    line = crew.input(later(6))
    assert line == "weside: you have no state text yet; since 14:10: Q2 asked"
    crew.asked("Q3", later(7))
    assert crew.input(later(8)) is None


def test_a_time_of_another_day_carries_its_date(crew):
    crew.write()
    crew.asked("Q1", later(1))
    assert "is from 2026-11-03 14:10;" in crew.input(later(24 * 60))


def test_the_log_has_one_line_per_reminder_and_per_text_and_never_the_text(crew):
    crew.write()
    crew.asked("Q1", later(1))
    for n in range(2, 6):
        crew.input(later(n))
    crew.write(at=later(9))
    assert crew.log() == [
        {"ts": iso(T0), "member": "ada", "event": "written", "cause": ["unasked"]},
        {"ts": iso(later(2)), "member": "ada", "event": "reminded", "cause": ["asked"]},
        {"ts": iso(later(9)), "member": "ada", "event": "written", "cause": ["reminded"]},
    ]


# --- who gets nothing, and what it costs an input -------------------------------------------------


@pytest.mark.parametrize("why", ["unbound", "a stranger", "another pin", "no circle", "no crew"])
def test_a_session_outside_gets_nothing_and_leaves_nothing(crew, why):
    crew.asked("Q1", later(5), session="Zed")
    crew.asked("Q2", later(5))
    sid = "sid-ada"
    if why == "unbound":
        crew.be("sid-w")
        sid = "sid-w"
    elif why == "a stranger":
        crew.be("sid-z", "Zed")
        sid = "sid-z"
    elif why == "another pin":
        crew.patch.setenv("WESIDE_COMPANION", "Bo")
    elif why == "no circle":
        crew.config()
    else:
        (crew.repo / ".weside" / "crew.json").unlink()
    assert [crew.input(later(n), sid) for n in (0, 6, 7)] == [None] * 3
    assert not (crew.state / "member-state").exists()


@pytest.mark.parametrize("state_dir", [None, "../state"])
def test_an_input_starts_no_program_and_opens_no_connection(crew, monkeypatch, state_dir):
    """The network may be gone: nothing here waits for it. A relative `state_dir` asks git elsewhere."""
    if state_dir:
        crew.crew({**CREW, "state_dir": str(Path("..") / state_dir)})
        monkeypatch.delenv("WE_STATE_DIR")
    crew.input(T0)
    crew.asked("Q1", later(1))

    def refused(*_a, **_k):
        raise AssertionError("an input reached outside")

    monkeypatch.setattr(subprocess, "Popen", refused)
    monkeypatch.setattr(subprocess, "run", refused)
    monkeypatch.setattr(socket, "socket", refused)
    assert crew.input(later(2)).endswith("Q1 asked")


def test_only_the_tail_of_a_long_log_is_read(crew):
    crew.write()
    log = crew.state / "board-questions.jsonl"
    log.write_text((json.dumps({"id": "Q9", "ask": "x" * 1000}) + "\n") * 5000)
    crew.asked("Q1", later(1))
    seen = []
    crew.patch.setattr(ms.json, "loads", lambda s, f=json.loads: seen.append(len(s)) or f(s))
    assert crew.input(later(2)).endswith("Q1 asked")
    assert sum(seen) < ms.QUESTIONS_TAIL + 10_000


def test_a_reminder_that_cannot_be_remembered_is_not_said(crew, monkeypatch):
    """Else it would come at every input."""
    crew.write()
    crew.asked("Q1", later(1))

    def full(*_a):
        raise OSError("disk full")

    monkeypatch.setattr(ms, "_write_atomic", full)
    assert [crew.input(later(n)) for n in (2, 3)] == [None, None]


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("ada.json", "weside: you have no state text yet; since 14:11: Q1 asked"),
        ("ada.seen", "weside: your state text is from 14:10; since then: Q1 asked"),
    ],
)
def test_a_broken_file_is_as_none_and_the_next_text_mends_it(crew, name, said):
    crew.write()
    (crew.state / "member-state" / name).write_text("[")
    assert crew.input(later(1)) is None
    crew.asked("Q1", later(2))
    assert crew.input(later(3)) == said
    assert crew.write(at=later(5)) == 0 and crew.kept()["text"] == TEXT
    assert crew.input(later(6)) is None


# --- parking: AC 11 -----------------------------------------------------------------------------


def test_parking_says_it_also_when_the_hook_did(crew, capsys):
    crew.write()
    assert board.main(["set", "state=parked"], now=later(1)) == 0
    assert capsys.readouterr().err == "", "a text that holds is not named"
    crew.asked("Q1", later(2))
    line = crew.input(later(3))
    assert line
    assert board.main(["set", "state=active"], now=later(4)) == 0
    assert capsys.readouterr().err == ""
    assert board.main(["set", "state=parked"], now=later(5)) == 0
    out = capsys.readouterr()
    assert out.err.strip() == line
    assert json.loads(out.out)["state"] == "parked", "stdout stays the one line it was"
    assert crew.log()[-1]["event"] == "parked"


def test_a_line_said_at_parking_is_not_said_again_by_the_hook(crew, capsys):
    crew.write()
    crew.asked("Q1", later(1))
    board.main(["set", "state=parked"], now=later(2))
    assert "Q1 asked" in capsys.readouterr().err
    assert crew.input(later(3)) is None
