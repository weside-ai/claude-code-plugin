"""crew_brief.py: what of the crew's brief leaves the machine, and which line is old.

The machine is `test_crew_document.World`: a crew of circle 5 with a second repo in circle 6, and
another crew's repo that names circle 5 too."""

from __future__ import annotations

import json
import os
import subprocess

import crew_brief
import pytest
import test_crew_document as base
from test_crew_document import CREW, TOKEN, UNTIL, git, items, repo

world = base.world  # the fixture
TODAY = UNTIL.date()
BRIEF = """# How we work

Intro text stays here.

## decides
- ada: Ada decides the order. (ADR-1, {today})
- Everyone asks before a release. (ADR-2, {today})

## question_path
- A question goes to the board. (docs/path.md, {today})

## order
- bo: Bo builds after Ada. (ADR-3, {today})
"""


def commit(path, day=None):
    env = {"GIT_COMMITTER_DATE": f"{day or TODAY}T12:00:00Z", "PATH": os.environ["PATH"]}
    git(path, "add", "-A")
    subprocess.run(
        [
            "git",
            "-C",
            str(path),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "-qm",
            "c",
            "--allow-empty",
        ],
        check=True,
        capture_output=True,
        env={**os.environ, **env},
    )


def lay(world, text=BRIEF, named="docs/brief.md", day=None):
    """The brief in the crew's repo, and the crew file that names it."""
    (world.app / "docs").mkdir(exist_ok=True)
    (world.app / "docs" / "brief.md").write_text(text.format(today=TODAY))
    crew = {**CREW, "files": {"brief": named}} if named is not None else CREW
    (world.app / ".weside" / "crew.json").write_text(json.dumps(crew))
    commit(world.app, day)


def lines(doc) -> dict:
    return {k: i["text"]["line"] for k, i in items(doc, "brief").items()}


def test_every_line_leaves_with_its_source_and_date(world):
    lay(world)
    docs = world.write()
    got = items(docs[5], "brief")
    first = got["decides:ada:6"]
    assert first["source"] == "brief" and first["written_at"] == f"{TODAY}T00:00:00Z"
    assert first["facts"] == {
        "topic": "decides",
        "member": "ada",
        "line_no": 6,
        "written_from": "ADR-1",
    }
    assert first["text"] == {"line": "Ada decides the order."}
    assert got["decides:all:7"]["facts"]["member"] is None
    assert set(got) == {
        "decides:ada:6",
        "decides:all:7",
        "question_path:all:10",
        "order:bo:13",
        "roles:ada:1",
        "roles:bo:2",
    }
    roles = got["roles:ada:1"]
    assert roles["text"]["line"] == "Ada holds the role coordinator."
    assert roles["facts"]["written_from"] == "crew.json"
    assert roles["written_at"] == f"{TODAY}T00:00:00Z"
    assert docs[5]["sources"]["brief"]["read"]
    assert "Intro" not in json.dumps(docs)
    assert not items(docs[6], "brief") and "brief" not in docs[6]["sources"]
    again = world.write(1)[5]
    assert again["revision"] == docs[5]["revision"]


def test_the_brief_of_another_crew_stays_here(world, tmp_path):
    """Its repo names the same circle."""
    lay(world)
    other = world.other / "docs"
    other.mkdir()
    (other / "brief.md").write_text(f"## order\n- the lab is secret. (x, {TODAY})\n")
    crew = {"version": 2, "roles": {"coordinator": "zed"}, "members": {"zed": {"name": "Zed"}}}
    crew["files"] = {"brief": "docs/brief.md"}
    (world.other / ".weside" / "crew.json").write_text(json.dumps(crew))
    commit(world.other)
    world.session("lab-master", world.other, {})
    assert "lab is secret" not in json.dumps(world.write())


def outside(world, tmp):
    lay(world, named="../plain/brief.md")
    (world.plain / "brief.md").write_text(f"## order\n- outside. (x, {TODAY})\n")


def link_out(world, tmp):
    lay(world)
    (world.plain / "brief.md").write_text(f"## order\n- outside. (x, {TODAY})\n")
    (world.app / "docs" / "brief.md").unlink()
    (world.app / "docs" / "brief.md").symlink_to(world.plain / "brief.md")


def gone(world, tmp):
    lay(world, named="docs/nothing.md")


def folder(world, tmp):
    lay(world, named="docs")


def too_large(world, tmp):
    lay(world, text="## order\n" + "- outside. (x, {today})\n" * 3000)


def not_text(world, tmp):
    lay(world)
    (world.app / "docs" / "brief.md").write_bytes(b"\xff\xfe outside")


@pytest.mark.parametrize(
    "breaks, gap",
    [
        (outside, "failed"),
        (link_out, "failed"),
        (gone, "missing"),
        (folder, "failed"),
        (too_large, "failed"),
        (not_text, "failed"),
    ],
)
def test_a_brief_that_cannot_be_read_is_a_gap(world, tmp_path, capsys, breaks, gap):
    """Also the lines read before: none of them leaves again. The rest of the document stands."""
    world.session("Ada", world.app, {})
    lay(world)
    assert lines(world.write()[5])
    breaks(world, tmp_path)
    doc = world.write(1)[5]
    assert not items(doc, "brief") and "outside" not in json.dumps(doc)
    source = doc["sources"]["brief"]
    assert (source["read"], source["gap"]) == (False, gap)
    assert items(doc, "session") and doc["members"]
    assert "brief" in capsys.readouterr().err


def test_without_the_key_nothing_changes(world):
    lay(world, named=None)
    world.session("Ada", world.app, {})
    before = world.write()[5]
    assert not items(before, "brief") and "brief" not in before["sources"]
    assert "question goes to the board" not in json.dumps(before)


@pytest.mark.parametrize(
    "line, why",
    [
        ("- No source here. ({today})", "source and date"),
        ("- No date here. (ADR-1)", "source and date"),
        ("- Never was. (ADR-1, 2026-02-30)", "no date"),
        ("- Not yet written. (ADR-1, 2999-01-01)", "ahead"),
        ("- nobody: Who is that. (ADR-1, {today})", "no member"),
        ("Prose in a section. (ADR-1, {today})", "no line"),
    ],
)
def test_a_line_that_is_none_is_left_out_and_named(world, capsys, line, why):
    lay(world, text=f"## order\n{line}\n")
    assert [k for k in lines(world.write()[5]) if k.startswith("order")] == []
    assert why in capsys.readouterr().err


@pytest.mark.parametrize("heading", ["## secrets", "## roles", "### order of battle"])
def test_a_topic_outside_the_closed_list_stays_here(world, capsys, heading):
    """`roles` comes from the crew file, never from a hand."""
    lay(world, text=f"{heading}\n- Kept at home. (ADR-1, {{today}})\n")
    assert "Kept at home" not in json.dumps(world.write())
    assert "no topic" in capsys.readouterr().err


def test_a_line_and_its_source_get_the_documents_redaction(world):
    """Keys and addresses, like every text; a path or a host name the crew wrote stays."""
    text = f"## order\n- Use {TOKEN} on box.example.org. ({TOKEN}, {{today}})\n"
    lay(world, text=text)
    [row] = [i for k, i in items(world.write()[5], "brief").items() if k.startswith("order")]
    assert row["text"]["line"] == "Use [REDACTED] on box.example.org."
    assert row["facts"]["written_from"] == "[REDACTED]"


def test_a_crew_file_that_broke_keeps_the_brief_as_it_was(world):
    lay(world)
    first = items(world.write()[5], "brief")
    (world.app / ".weside" / "crew.json").write_text('{"version": 2, "members": 3}')
    assert items(world.write(1)[5], "brief") == first


@pytest.mark.parametrize("value", [5, ["x.md"]])
def test_a_brief_that_is_no_path_is_refused_or_a_gap(world, value):
    lay(world, named=value)
    path = world.app / ".weside" / "crew.json"
    with pytest.raises(crew_brief.crew_mod.CrewError, match=r"files\.brief"):
        crew_brief.crew_mod.load(path)
    with pytest.raises(crew_brief.UnreadError) as got:
        crew_brief.read(path, {"files": {"brief": value}}, TODAY)
    assert got.value.gap == "failed"


# --- the sweep -------------------------------------------------------------------------------------


def check(world, capsys) -> str:
    assert crew_brief.main(["--from", str(world.app)], today=TODAY) == 0
    return capsys.readouterr().out


def test_a_line_older_than_seven_days_is_named(world, capsys):
    text = "## order\n- Seven. (ADR-1, 2000-01-01)\n- Fresh. (ADR-2, {today})\n"
    lay(world, text=text)
    out = check(world, capsys)
    assert "line 2: older than 7 days" in out and "line 3" not in out


def test_a_source_file_committed_after_the_line_is_named(world, capsys):
    """By git, never by the file's time on disk."""
    lay(world)
    (world.app / "docs" / "path.md").write_text("new")
    commit(world.app, "2099-01-01")
    out = check(world, capsys)
    assert "line 10: docs/path.md changed on 2099-01-01" in out
    (world.app / "docs" / "path.md").touch()
    assert "line 6" not in out


def test_a_source_changed_the_same_day_is_not_named(world, capsys):
    lay(world)
    (world.app / "docs" / "path.md").write_text("new")
    commit(world.app)
    assert "changed" not in check(world, capsys)


def test_the_check_of_a_crew_without_a_brief(world, capsys):
    lay(world, named=None)
    assert "files.brief" in check(world, capsys)


def test_the_check_of_a_brief_that_cannot_be_read_fails(world, capsys):
    lay(world, named="docs/nothing.md")
    assert crew_brief.main(["--from", str(world.app)], today=TODAY) == 1


def test_the_crew_file_may_name_a_brief_that_is_not_there(world, tmp_path):
    other = repo(tmp_path / "fresh", 5, "acme/fresh", {**CREW, "files": {"brief": "gone.md"}})
    path = other / ".weside" / "crew.json"
    assert crew_brief.crew_mod.load(path)["files"]["brief"] == "gone.md"
