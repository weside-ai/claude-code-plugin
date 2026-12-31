"""crew_terminal_answers.py: what a companion's entries look like in the terminal, and an answer to one."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import crew_terminal_answers as cta  # noqa: E402

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
SEEN = "2026-12-20T09:00:00.120000+00:00"
KEY = "weside:7c9e6679-7425-40de-944b-e07fc1f90ae7"
CHANGED = (
    "W12: your answer doesn't count yet, Ada has added to the question. "
    "Read it again, then answer."
)
UNREACHABLE = (
    "W12: weside can't be reached. Your answer is saved and will be sent later by itself."
)


def beside(sentence: str) -> str:
    """The sentence as it stands at its question, whose line already begins with the number."""
    text = sentence.replace("W12: ", "", 1)
    return f"Y{text[1:]}" if text.startswith("your ") else text


def ago(**delta) -> str:
    return (NOW - timedelta(**delta)).isoformat()


def question(ask="Which door?", *, state="open", written=SEEN, title=None, key=KEY, **facts):
    base = {"question_id": "W12", "state": state, "key": None, "cause": "info"}
    base.update(asked_at=ago(hours=3), closed_at=None, title_withheld=False, urgent=False)
    base.update(companion_id=7, companion_name="Ada", withdrawn_because=None)
    text = {"ask": ask, "recommendation": "the left one", "key_title": title}
    return {
        "kind": "question",
        "key": key,
        "origin": "weside",
        "source": None,
        "written_at": written,
        "facts": {**base, **facts},
        "text": text,
    }


def entry(kind, key, text=None, *, written=None, **facts):
    facts = {"companion_id": 7, "companion_name": "Ada", **facts}
    return {
        "kind": kind,
        "key": key,
        "origin": "weside",
        "written_at": written or ago(hours=2),
        "facts": facts,
        "text": text,
    }


def work_item(key, title, **facts):
    return {"kind": "work_item", "key": key, "facts": facts, "text": {"title": title}}


class Laid(cta.Place):
    """A place the fixture hangs `lay` on."""


@pytest.fixture
def place(tmp_path):
    """A circle's files, and `lay(items)` that writes the carrier's board file."""
    folder = tmp_path / "crew"
    folder.mkdir()
    here = Laid(folder, 5)

    def lay(*items, reachable=True, reason=None, **more):
        doc = {"schema_version": 1, "reachable": reachable, "reason": reason}
        doc.update(state={"board": {}, "items": list(items)}, changes=[], **more)
        here.board.write_text(json.dumps(doc), encoding="utf-8")

    here.lay = lay
    return here


def give(place, kind="accept", seen=SEEN, text=None, now=NOW, number="W12"):
    return cta.answer(place, number, kind, seen=seen, text=text, now=now)


def files(place):
    return sorted(p.name for p in place.answers.iterdir()) if place.answers.exists() else []


def end(place, outcome, *, at=None, answer=None, **more):
    """The carrier's outcome beside an answer it discarded."""
    place.answers.mkdir(exist_ok=True)
    answer = answer or str(uuid.uuid4())
    said = {"outcome": outcome, "reason": None, "answered_from": None, "question_key": KEY}
    said.update(question_id="W12", companion_name="Ada", at=at or ago(minutes=5))
    said.update(more)
    (place.answers / f"{answer}.outcome.json").write_text(json.dumps(said), encoding="utf-8")
    (place.answers / f"{answer}.json").unlink(missing_ok=True)
    return answer


def said(place, now=NOW):
    """Every sentence the terminal shows, at its question or above the list."""
    shown = cta.view(place, now)
    return [*shown["notices"], *(n for q in shown["questions"] for n in q["notices"])]


# --- the answer file --------------------------------------------------------------------------


def test_the_answer_is_one_whole_file_of_the_contract(place):
    """Red arm: lost (the carrier finds no zone in `answered_at`) and sent for a changed question."""
    place.lay(question())
    got = give(place, "followup", text="Which house?")
    [name] = files(place)
    held = json.loads((place.answers / name).read_text())
    assert name == f"{held['client_answer_id']}.json"
    assert str(uuid.UUID(held["client_answer_id"])) == held["client_answer_id"]
    assert held == {
        "client_answer_id": held["client_answer_id"],
        "question_key": KEY,
        "question_id": "W12",
        "companion_name": "Ada",
        "kind": "followup",
        "text": "Which house?",
        "question_written_at": SEEN,
        "seen_answer": None,
        "answered_at": "2026-12-20T12:00:00.000Z",
    }
    assert got["given"] == held
    assert (place.answers / name).stat().st_mode & 0o777 == 0o600
    assert place.answers.stat().st_mode & 0o777 == 0o700


def test_a_half_written_answer_never_carries_an_answers_name(place, monkeypatch):
    place.lay(question())
    moved = []

    def stop(src, dst):
        moved.append((Path(src).name, Path(dst).name))
        raise OSError("disk full")

    monkeypatch.setattr(cta.os, "replace", stop)
    with pytest.raises(OSError, match="disk full"):
        give(place)
    [(temp, final)] = moved
    assert not temp.endswith(".json") and final.endswith(".json")
    assert files(place) == []


@pytest.mark.parametrize("kind", ["accept", "deny"])
def test_a_yes_or_no_counts_only_for_the_version_that_was_shown(place, kind):
    """Red arm: the companion added to the question between the look and the press."""
    place.lay(question("Which door, and which key?", written=ago(minutes=1)))
    with pytest.raises(cta.NotTakenError) as refused:
        give(place, kind)
    assert (refused.value.code, str(refused.value)) == ("changed", CHANGED)
    with pytest.raises(cta.NotTakenError) as refused:
        give(place, kind, seen=None)
    assert refused.value.code == "unseen"
    assert files(place) == []
    give(place, "followup", seen=SEEN)  # goes through
    assert len(files(place)) == 1


def test_the_same_moment_in_another_spelling_is_the_same_version(place):
    place.lay(question(written="2026-12-20T09:00:00.12Z"))
    give(place)
    [name] = files(place)
    held = json.loads((place.answers / name).read_text())
    assert held["question_written_at"] == "2026-12-20T09:00:00.12Z"


def test_one_press_is_one_answer(place):
    """Red arm: doubled. Two processes at once, and a second press while the first one waits."""
    place.lay(question())
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _i: give(place)["code"], range(8)))
    assert sorted(codes) == ["given", *["waiting"] * 7]
    for other in ("deny", "followup"):
        with pytest.raises(cta.NotTakenError) as refused:
            give(place, other)
        assert str(refused.value) == (
            "W12: your earlier answer (accepted) is already waiting to be sent. "
            "This one wasn't saved."
        )
    assert len(files(place)) == 1


def test_the_answers_are_read_before_the_board_and_both_under_the_lock(place, monkeypatch):
    """Red arm: the carrier sent a follow-up between the two reads, and the press wrote it again."""
    place.lay(question())
    order = []
    for name in ("_given", "_board"):
        real = getattr(cta, name)
        monkeypatch.setattr(
            cta, name, lambda p, name=name, real=real: (order.append((name, held(p))), real(p))[1]
        )

    def held(p):
        with (p.folder / "5.answers.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
        return False

    give(place, "followup", text="Why?")
    assert order == [("_given", True), ("_board", True)]


def test_the_folder_is_on_disk_with_the_answer(place, monkeypatch):
    place.lay(question())
    synced = []
    real = os.fsync

    def note(fd):
        synced.append(os.readlink(f"/proc/self/fd/{fd}") if Path("/proc/self/fd").exists() else fd)
        real(fd)

    monkeypatch.setattr(cta.os, "fsync", note)
    give(place, "followup", text="Why?")
    assert len(synced) == 3  # the new folder's entry, the file, the file's name
    give(place, "update")
    assert len(synced) == 5
    if isinstance(synced[0], str):
        assert (synced[0], synced[2]) == (str(place.folder), str(place.answers))


def test_a_follow_up_may_be_followed_by_a_yes(place):
    place.lay(question())
    assert give(place, "followup", text="Why?")["code"] == "given"
    assert give(place, "followup", text="Why?")["code"] == "waiting"
    assert give(place, "accept", now=NOW + timedelta(seconds=9))["code"] == "given"
    assert len(files(place)) == 2


def test_an_answer_whose_end_is_known_does_not_stand_in_the_way(place):
    place.lay(question())
    first = give(place)["given"]["client_answer_id"]
    path = place.answers / f"{first}.json"
    kept = path.read_text()
    end(place, "changed", answer=first)
    path.write_text(kept)  # the carrier wrote the outcome and has not discarded it yet
    assert give(place)["code"] == "given"


@pytest.mark.parametrize(
    ("asked", "kind", "code"),
    [
        (question(state="answered"), "accept", "closed"),
        (question(state="withdrawn"), "followup", "closed"),
        (question(question_id="W13"), "accept", "unknown"),
        ({**question(), "origin": "machine"}, "accept", "unknown"),
        (question(), "withdraw", "kind"),
        (question(), "read", "kind"),
    ],
)
def test_what_cannot_be_answered_writes_nothing(place, asked, kind, code):
    place.lay(asked)
    with pytest.raises(cta.NotTakenError) as refused:
        give(place, kind)
    assert refused.value.code == code and files(place) == []


def test_a_yes_needs_a_recommendation(place):
    asked = question()
    asked["text"]["recommendation"] = "\x1b[31m "
    place.lay(asked)
    with pytest.raises(cta.NotTakenError):
        give(place)
    assert files(place) == []


@pytest.mark.parametrize("text", ["x" * 4001, "a\udc80b"], ids=["long", "surrogate"])
def test_words_weside_cannot_take_are_refused_not_cut(place, text):
    place.lay(question())
    with pytest.raises(cta.NotTakenError):
        give(place, "followup", text=text)
    assert files(place) == []


def test_the_owners_words_lose_what_is_no_text(place):
    place.lay(question())
    assert give(place, "deny", text=" no\x00,\x1b[2J later \n")["given"]["text"] == "no, later"


def test_without_a_readable_board_nothing_is_written(place):
    for lay in (lambda: None, lambda: place.board.write_text("{"), lambda: place.lay(schema=1)):
        lay()
        with pytest.raises(cta.NotTakenError):
            give(place)
    place.board.write_text(json.dumps({"schema_version": 2, "state": {"items": [question()]}}))
    with pytest.raises(cta.NotTakenError):
        give(place)
    assert files(place) == []


# --- the sentences ----------------------------------------------------------------------------

SENTENCES = [
    ("changed", {}, CHANGED),
    (
        "superseded",
        {"answered_from": "app"},
        "W12: your answer from the app counts. The one saved here wasn't used.",
    ),
    ("superseded", {"answered_from": "cli"}, None),
    ("superseded", {"answered_from": "companion"}, None),
    ("superseded", {}, None),
    (
        "withdrawn",
        {},
        "W12: Ada has withdrawn the question. Your saved answer wasn't used, "
        "and there's nothing you need to do.",
    ),
    (
        "refused",
        {"reason": "signed_out"},
        "W12: your answer didn't arrive, weside is rejecting this computer's sign-in. "
        "Answer the question in the app. Sign in again: `weside auth login`",
    ),
    (
        "refused",
        {"reason": "second_factor"},
        "W12: your answer didn't arrive, weside is rejecting this computer's sign-in. "
        "Answer the question in the app.",
    ),
    *(
        (
            "refused",
            {"reason": reason},
            "W12: your answer didn't arrive. Check in the app whether the question is still open.",
        )
        for reason in ("no_circle", "not_taken", None)
    ),
    ("of a later version", {}, None),
]


@pytest.mark.parametrize("state", ["open", "answered", None])
@pytest.mark.parametrize(("outcome", "more", "sentence"), SENTENCES, ids=range(len(SENTENCES)))
def test_each_outcome_has_its_sentence_word_for_word(place, outcome, more, sentence, state):
    """Also hours after the press, for a question still open, closed, or gone from the board."""
    place.lay(*([question(state=state)] if state else []))
    end(place, outcome, at=ago(hours=9), **more)
    shown = cta.view(place, NOW)
    wanted = [sentence] if sentence else []
    if state == "open":
        assert (
            shown["questions"][0]["notices"] == [beside(s) for s in wanted]
            and shown["notices"] == []
        )
    else:
        assert shown["notices"] == wanted and shown["questions"] == []


def test_a_changed_question_shows_its_new_text_right_below_the_sentence(place):
    place.lay(question("Which door?\nAnd which key?", written=ago(minutes=1)))
    end(place, "changed")
    lines = [line["text"] for line in cta.view(place, NOW)["owner"]]
    at = lines.index(beside(CHANGED))
    assert lines[at + 1 : at + 3] == ["Which door?", "And which key?"]


def test_a_later_answer_takes_the_old_sentence_away(place):
    place.lay(question())
    end(place, "changed", at=ago(minutes=5))
    assert said(place) == [
        "Your answer doesn't count yet, Ada has added to the question. Read it again, then answer."
    ]
    later = give(place, "deny")["given"]["client_answer_id"]
    assert said(place) == []
    end(place, "refused", reason="not_taken", at=NOW.isoformat(), answer=later)
    assert said(place)[-1].startswith("Your answer didn't arrive.")


def test_an_unreachable_weside_says_the_answer_is_kept(place):
    place.lay(question(), reachable=False, reason={"code": "network"})
    assert said(place) == []
    give(place)
    assert said(place) == [beside(UNREACHABLE)]
    place.lay(question(), reachable=False, reason={"code": "other_account"})
    assert said(place) == []  # the board's own line says why
    place.lay(question())
    assert said(place) == []


def test_an_outcome_nobody_can_read_ends_nothing_and_says_nothing(place):
    place.lay(question(), reachable=False)
    mine = give(place)["given"]["client_answer_id"]
    (place.answers / f"{mine}.outcome.json").write_text("{")
    (place.answers / "note.json").write_text(json.dumps({"outcome": "changed"}))
    (place.answers / f"{uuid.uuid4()}.json").write_text("[]")
    (place.answers / f"{uuid.uuid4()}.outcome.json").write_text("[]")
    assert said(place) == []
    assert cta.view(place, NOW)["questions"][0]["given"] is None


def test_the_sentences_stand_without_a_board(place):
    end(place, "changed")
    assert said(place) == [CHANGED]
    place.board.write_text("{")
    assert said(place) == [CHANGED]


# --- the entries ------------------------------------------------------------------------------


def texts(lines):
    return [line["text"] for line in lines]


def test_a_note_stands_under_its_companion_with_its_time(place):
    place.lay(
        {"kind": "session", "key": "sid-1", "facts": {"name": "build"}, "text": {}},
        entry(
            "note", "n1", {"text": "Look at the hinge."}, target_kind="session", target_key="sid-1"
        ),
        entry(
            "note",
            "n2",
            {"text": "Two\nlines"},
            written="2026-12-18T07:05:00Z",
            target_kind="work_item",
            target_key="PROJ-7",
        ),
    )
    shown = cta.view(place, NOW)
    assert texts(shown["entries"]) == [
        "build · Note from Ada · today 10:00 UTC",
        "Look at the hinge.",
        "PROJ-7 · Note from Ada · 18 Dec 07:05 UTC",
        "Two",
        "lines",
    ]
    assert [n["text"] for n in cta.notes_of(place, "sid-1", NOW)] == ["Look at the hinge."]
    assert [n["by"] for n in cta.notes_of(place, "PROJ-7", NOW)] == ["Note from Ada"]


def test_state_order_and_mark_name_their_companion(place):
    place.lay(
        entry("own_state", "7", {"doing": "Reads the plans"}, waiting_on="human"),
        entry("own_state", "8", {"doing": "Writes"}, companion_name="Bo", waiting_on="Ada"),
        entry("column_order", "selected", keys=["PROJ-2", "PROJ-1"]),
        entry("mark", "PROJ-2", important=True),
        entry("mark", "PROJ-3", important=False),
    )
    assert texts(cta.view(place, NOW)["entries"]) == [
        "Ada, from weside · today 10:00 UTC · Waiting for you",
        "Reads the plans",
        "Bo, from weside · today 10:00 UTC · Waiting for Ada",
        "Writes",
        "Ready: PROJ-2, PROJ-1 · Order set by Ada, today 10:00 UTC",
        "PROJ-2 · Marked important by Ada, today 10:00 UTC",
    ]


@pytest.mark.parametrize(
    ("beside", "withheld", "title"),
    [
        (work_item("PROJ-7", "New hinge"), False, "New hinge"),
        (work_item("PROJ-7", "New hinge"), True, None),
        (work_item("PROJ-7", "New hinge", title_withheld=True), False, None),
        (work_item("PROJ-7", None), False, None),
        (work_item("PROJ-8", "Another"), False, None),
    ],
)
def test_the_title_is_the_work_items_and_only_where_it_may_be_shown(
    place, beside, withheld, title
):
    place.lay(question(key=KEY, title_withheld=withheld), beside)
    asked = question(title_withheld=withheld)
    asked["facts"]["key"] = "PROJ-7"
    place.lay(asked, beside)
    [shown] = cta.view(place, NOW)["questions"]
    assert (shown["key"], shown["key_title"]) == ("PROJ-7", title)


def test_open_questions_oldest_first_the_urgent_one_ahead(place):
    place.lay(
        question(question_id="W3", key="weside:c", asked_at=ago(hours=1)),
        question(question_id="W2", key="weside:b", asked_at=ago(hours=5)),
        question(question_id="W4", key="weside:d", asked_at=ago(minutes=1), urgent=True),
        question(question_id="W1", key="weside:a", state="answered"),
    )
    shown = cta.view(place, NOW)["questions"]
    assert [q["id"] for q in shown] == ["W4", "W2", "W3"]
    assert (
        texts(cta.view(place, NOW)["owner"])[0]
        == "W4 · Ada, from weside · urgent · today 11:59 UTC"
    )


UNSEEN = "\u034f\u17b4\u17b5\ufe00\ufe0d\u00ad\u180e\u206a\u206f\ufff9\ufffb\u115f\u1160\u3164\uffa0\u2800\U000e0100\U000e01ef"
EVIL = f"\x1b]0;owned\x07\x1b[2J\x9b31mred\x00\u202e\u200b\U000e0041\x7f{UNSEEN}"


def strings(value):
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in (k, *strings(v))]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return [value] if isinstance(value, str) else []


def test_no_control_character_or_escape_leaves_in_any_field(place):
    """The one filter of the three outlets: every text weside can carry runs through it."""
    asked = question(EVIL, companion_name=f"Ada\n{EVIL}", key=KEY)
    asked["text"]["recommendation"] = EVIL
    asked["facts"]["key"] = f"PROJ-7{EVIL}"
    place.lay(
        asked,
        work_item(f"PROJ-7{EVIL}", EVIL),
        {"kind": "session", "key": f"s{EVIL}", "facts": {"name": EVIL}, "text": {}},
        entry("note", "n", {"text": EVIL}, target_kind="session", target_key=f"s{EVIL}"),
        entry("own_state", "7", {"doing": EVIL}, waiting_on=EVIL, companion_name=EVIL),
        entry("column_order", EVIL, keys=[EVIL]),
        entry("mark", EVIL, important=True),
    )
    end(place, "withdrawn", companion_name=f"Ada {EVIL}")
    shown = strings(cta.view(place, NOW)) + strings(cta.notes_of(place, "sred", NOW))
    assert "red" in shown
    for text in shown:
        assert cta.clean(text) == text and not set(UNSEEN) & set(text)
        assert not any((ord(c) < 32 and c != "\n") or 126 < ord(c) < 160 for c in text), text


def test_an_answer_that_lies_there_is_never_reported_as_not_saved(place, monkeypatch):
    place.lay(question())
    place.answers.mkdir()

    def fail(_path):
        raise OSError("no sync of folders here")

    monkeypatch.setattr(cta, "_sync_folder", fail)
    assert give(place)["code"] == "given" and len(files(place)) == 1


def test_an_emoji_keeps_what_joins_and_colours_it():
    for text in ("\U0001f469\u200d\U0001f4bb", "\u2764\ufe0f", "\u2764\ufe0e"):
        assert cta.clean(text) == text


def test_a_name_that_is_no_name_keeps_the_sentence_whole(place):
    place.lay(question(companion_name="\U0001f98a"))
    end(place, "changed", companion_name="\U0001f98a")
    [sentence] = said(place)
    assert "\U0001f98a" not in sentence and "  " not in sentence


def test_one_broken_row_takes_no_other_with_it(place):
    place.lay(
        "x",
        None,
        {"kind": "note"},
        {"kind": "question", "origin": "weside", "key": KEY, "facts": [], "text": 3},
        entry("note", "n", 7, target_kind=None, target_key=None, companion_name=None),
        entry("column_order", None, keys="PROJ-1"),
        entry("own_state", "7", {"doing": 4}, waiting_on=3),
        question(),
    )
    assert [q["id"] for q in cta.view(place, NOW)["questions"]] == ["W12"]


# --- finding the files, the command line ------------------------------------------------------


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / ".weside").mkdir(parents=True)
    crew = root / ".weside" / "crew.json"
    crew.write_text(json.dumps({"version": 2, "name": "demo", "members": {}, "roles": {}}))
    (root / ".weside" / "config.json").write_text('{"weside": {"circle_id": 5}}')
    monkeypatch.setenv("WE_STATE_DIR", str(tmp_path))
    monkeypatch.chdir(root)
    return crew


def call(crew, *argv):
    run = [sys.executable, str(HERE / "crew_terminal_answers.py"), *argv, "--crew", str(crew)]
    return subprocess.run(run, capture_output=True, text=True, check=False, env=os.environ)


def test_the_panes_command_line_shows_answers_and_refuses(place, repo):
    place.lay(question())
    shown = json.loads(call(repo, "view").stdout)
    assert [q["id"] for q in shown["questions"]] == ["W12"]
    assert shown["watch"] == [str(place.board), str(place.answers)]
    late = call(repo, "answer", "W12", "accept", "--seen", ago(hours=9))
    assert (late.returncode, late.stderr.strip()) == (4, CHANGED)
    done = call(repo, "answer", "W12", "accept", "--seen", shown["questions"][0]["written_at"])
    assert (done.returncode, done.stderr) == (0, "")
    [asked] = json.loads(call(repo, "view").stdout)["questions"]
    assert asked["given"].startswith("✓ accepted ") and asked["closed"] is True


def test_without_a_circle_there_is_nothing(repo, place):
    place.lay(question())
    (repo.parent / "config.json").write_text("{}")
    assert json.loads(call(repo, "view").stdout) == {"off": True}
    assert call(repo, "answer", "W12", "deny", "--seen", SEEN).returncode == 4
