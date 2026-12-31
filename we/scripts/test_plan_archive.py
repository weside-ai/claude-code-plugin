"""plan_archive.py on a real repo with a bare origin: what moves and what stays."""

from __future__ import annotations

import json
import subprocess

import plan_archive as pa
import pytest

EPIC = "---\ntype: epic-plan\nticket: A-1\n---\n# Epic\n"


def story(key, epic="A-1", depends="[]"):
    return f"---\nstory: {key}\nepic: {epic}\ndepends_on: {depends}\n---\n# {key}\n"


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{name}_NAME", "t")
        monkeypatch.setenv(f"GIT_{name}_EMAIL", "t@example.invalid")
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)

    def commit(files):
        for rel, text in files.items():
            path = work / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        git(work, "add", "-A")
        git(work, "commit", "-qm", "x")
        git(work, "push", "-q", "origin", "HEAD:main")

    config = {"plans": {"land": "push", "secret_scan": "none"}}
    commit({"docs/plans/big-epic.md": EPIC, ".weside/config.json": json.dumps(config)})
    return work, commit


def run(work, done, prs=None):
    return pa.plan(
        work,
        "origin/main",
        work / "docs/plans/big-epic.md",
        lambda key: key in done,
        {} if prs is None else prs,
    )


def test_done_story_of_the_epic_moves_and_others_are_not_looked_at(repo):
    work, commit = repo
    commit(
        {
            "docs/plans/A-2-story.md": story("A-2"),
            "docs/plans/A-3-story.md": story("A-3", epic="big"),
            "docs/plans/B-1-story.md": story("B-1", epic="null"),
            "docs/notes.md": "see docs/plans/A-2-story.md\n",
        }
    )
    assert run(work, {"A-2", "A-3", "B-1"}) == (["A-2-story.md", "A-3-story.md"], {})


def test_open_ticket_stays(repo):
    work, commit = repo
    commit({"docs/plans/A-2-story.md": story("A-2")})
    assert run(work, set()) == ([], {"A-2-story.md": "ticket A-2 is not Done"})


def test_path_named_outside_docs_stays(repo):
    work, commit = repo
    commit({"docs/plans/A-2-story.md": story("A-2"), "src/x.py": "# docs/plans/A-2-story.md\n"})
    assert run(work, {"A-2"})[1] == {"A-2-story.md": "named by src/x.py"}


def test_depends_on_of_an_open_story_stays(repo):
    work, commit = repo
    commit(
        {
            "docs/plans/A-2-story.md": story("A-2"),
            "docs/plans/B-1-story.md": story("B-1", epic="null", depends="[A-2]"),
        }
    )
    assert run(work, {"A-2"})[1] == {"A-2-story.md": "depends_on of the open story B-1"}
    assert run(work, {"A-2", "B-1"})[0] == ["A-2-story.md"]


def test_open_pr_stays_and_unreadable_prs_keep_all(repo):
    work, commit = repo
    commit({"docs/plans/A-2-story.md": story("A-2")})
    assert run(work, {"A-2"}, {"docs/plans/A-2-story.md": 7})[1] == {
        "A-2-story.md": "open PR #7 changes it"
    }
    unreadable = pa.plan(
        work, "origin/main", work / "docs/plans/big-epic.md", lambda _key: True, None
    )
    assert unreadable[1] == {"A-2-story.md": "open PRs not readable"}


def test_same_name_in_the_archive_stays(repo):
    work, commit = repo
    commit({"docs/plans/A-2-story.md": story("A-2"), "docs/plans/_archive/A-2-story.md": "old\n"})
    assert run(work, {"A-2"})[1] == {
        "A-2-story.md": "docs/plans/_archive/A-2-story.md exists already"
    }


def test_lands_a_pure_rename_without_an_archive_or_ticketing_before(repo, monkeypatch, capsys):
    work, commit = repo
    commit({"docs/plans/A-2-story.md": story("A-2")})
    monkeypatch.setattr(pa, "done_check", lambda _board: lambda _key: True)
    assert pa.main([str(work / "docs/plans/big-epic.md")]) == 0, capsys.readouterr().err
    git(work, "fetch", "-q", "origin")
    moved = git(work, "diff", "-M", "--name-status", "origin/main~1", "origin/main")
    assert moved.split() == ["R100", "docs/plans/A-2-story.md", "docs/plans/_archive/A-2-story.md"]
    assert git(work, "worktree", "list").count("\n") == 1


def test_without_crew_and_board_nothing_moves_and_nothing_fails(repo, monkeypatch, capsys):
    work, commit = repo
    commit({"docs/plans/A-2-story.md": story("A-2")})
    monkeypatch.setattr(pa.snap, "locate", lambda _board: (None, None))
    assert pa.main([str(work / "docs/plans/big-epic.md")]) == 0
    assert "ticket A-2 is not Done" in capsys.readouterr().out


def test_without_push_landing_it_exits_3_and_keeps_the_tree(repo, monkeypatch, capsys):
    work, commit = repo
    commit({"docs/plans/A-2-story.md": story("A-2"), ".weside/config.json": "{}"})
    monkeypatch.setattr(pa, "done_check", lambda _board: lambda _key: True)
    assert pa.main([str(work / "docs/plans/big-epic.md")]) == pa.NOT_LANDED
    assert "PR way from" in capsys.readouterr().out
    assert git(work, "worktree", "list").count("\n") == 2


def test_a_failed_commit_leaves_no_worktree(repo, monkeypatch):
    work, commit = repo
    commit({"docs/plans/A-2-story.md": story("A-2")})
    monkeypatch.setattr(pa, "done_check", lambda _board: lambda _key: True)
    hook = work / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert pa.main([str(work / "docs/plans/big-epic.md")]) == 2
    assert git(work, "worktree", "list").count("\n") == 1
