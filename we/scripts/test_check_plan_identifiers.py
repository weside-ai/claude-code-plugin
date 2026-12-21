"""check-plan-identifiers.py against a real git repo with an `origin/main` ref."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("check-plan-identifiers.py")


@pytest.fixture()
def repo(tmp_path):
    def git(*a):
        subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "apps" / "api" / "app").mkdir(parents=True)
    (tmp_path / "apps" / "api" / "app" / "consumer.py").write_text(
        "class ThreadLock:\n    pass\n\ndef run_turn():\n    KIND_SPECS = {}\n"
    )
    git("add", "-A")
    git("-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "-m", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    return tmp_path


def check(repo, plan):
    (repo / "plan.md").write_text(plan)
    res = subprocess.run(
        [sys.executable, str(SCRIPT), "plan.md", "--ref", "origin/main"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode, res.stdout.splitlines()


def test_existing_names_and_paths_pass(repo):
    plan = (
        "Touch `app/consumer.py:12` and `apps/api/app/`; `ThreadLock` guards `run_turn()`,\n"
        "`KIND_SPECS[kind]` is a lookup, plain words like `queue` are no claim.\n"
    )
    code, out = check(repo, plan)
    assert (code, out[-1]) == (0, "5 claims checked, 0 missing")


def test_a_claimed_name_without_hit_is_named_with_its_line(repo):
    plan = "## Context\n\n`ThreadLock` exists.\n`WAKE_PROFILES` has a row per wake.\n`app/gone.py` too.\n"
    code, out = check(repo, plan)
    assert code == 1
    assert out == [
        "missing: WAKE_PROFILES (line 4)",
        "missing: app/gone.py (line 5)",
        "3 claims checked, 2 missing",
    ]


def test_new_other_repo_placeholders_and_fences_are_skipped(repo):
    plan = (
        "`NEW_THING` (new) and `other/x.md` (other repo) and `docs/plans/<KEY>-story.md`\n"
        "```python\nMISSING_IN_FENCE = 1\n```\n"
    )
    code, out = check(repo, plan)
    assert (code, out) == (0, ["0 claims checked, 0 missing"])


def test_a_name_marked_new_that_main_already_carries_is_named(repo):
    """A consumer plan built `ThreadLock (new)` a second time after main had merged it."""
    plan = "`ThreadLock` (new) guards the turn; `FreshThing` (not on main) comes with it.\n"
    code, out = check(repo, plan)
    assert code == 1
    assert out[0] == "exists: ThreadLock (line 1): marked new, already on origin/main"
    assert not any("FreshThing" in line for line in out)


def test_a_committed_plan_never_proves_its_own_new_names(repo):
    """Red arm of `exists:`: the plan on main names `FreshThing (new)`; that is no code."""
    plans = repo / "docs" / "plans"
    plans.mkdir(parents=True)
    (plans / "PROJ-1-story.md").write_text("`FreshThing` (new) lands here.\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.email=a@b",
            "-c",
            "user.name=a",
            "commit",
            "-qm",
            "plan",
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", "refs/remotes/origin/main", "HEAD"], check=True
    )
    code, out = check(repo, "`FreshThing` (new) lands here.\n")
    assert code == 0 and not any(line.startswith("exists:") for line in out), out


def _commit(repo, message):
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.email=a@b",
            "-c",
            "user.name=a",
            "commit",
            "-qm",
            message,
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", "refs/remotes/origin/main", "HEAD"], check=True
    )


def test_exists_matches_whole_words_only(repo):
    """Red arm: `send_email (new)` is not on main because `send_email_batch` is."""
    (repo / "mail.py").write_text("def send_email_batch():\n    pass\n")
    _commit(repo, "batch")
    code, out = check(repo, "`send_email` (new) sends one.\n")
    assert code == 0 and not any(line.startswith("exists:") for line in out), out


def test_the_plan_of_a_merged_story_does_not_fire(repo, tmp_path):
    """Red arm: PROJ-7 merged and built `fresh_thing`; its own plan still says (new)."""
    (repo / "fresh.py").write_text("def fresh_thing():\n    pass\n")
    _commit(repo, "feat(PROJ-7): fresh thing (#12)")
    plan = tmp_path / "PROJ-7-story.md"
    plan.write_text("`fresh_thing` (new) lands here.\n")
    out = subprocess.run(
        [sys.executable, str(SCRIPT), str(plan), "--ref", "origin/main"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0 and "exists:" not in out.stdout, out.stdout
    other = tmp_path / "PROJ-8-story.md"
    other.write_text("`fresh_thing` (new) lands here.\n")
    out = subprocess.run(
        [sys.executable, str(SCRIPT), str(other), "--ref", "origin/main"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 1 and "exists: fresh_thing" in out.stdout


def test_only_a_commit_with_the_exact_story_key_counts(repo, tmp_path):
    """PROJ-377 built `fresh_thing`: the plan of PROJ-37 fires, a prefix of the key is no match."""
    (repo / "fresh.py").write_text("def fresh_thing():\n    pass\n")
    _commit(repo, "feat: fresh thing\n\nPROJ-377")
    (repo / "note.txt").write_text("unrelated\n")
    _commit(repo, "docs(PROJ-37): names no new code")
    codes = {}
    for key in ("PROJ-37", "PROJ-377"):
        plan = tmp_path / f"{key}-story.md"
        plan.write_text("`fresh_thing` (new) lands here.\n")
        codes[key] = subprocess.run(
            [sys.executable, str(SCRIPT), str(plan), "--ref", "origin/main"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        ).returncode
    assert codes == {"PROJ-37": 1, "PROJ-377": 0}


def test_names_inside_or_overlapping_a_found_name_are_found(repo):
    """`git grep -o` prints one name per place: `turn_kind`, `kind_spec` and `spec_row` share one."""
    (repo / "row.py").write_text("turn_kind_spec_row = 1\n")
    (repo / "blob.bin").write_bytes(b"\x00 blob_only \x00")
    _commit(repo, "row")
    names = ["turn_kind_spec_row", "turn_kind", "kind_spec", "spec_row", "blob_only", "gone_name"]
    code, out = check(repo, " ".join(f"`{n}`" for n in names) + "\n")
    assert (code, out) == (1, ["missing: gone_name (line 1)", "6 claims checked, 1 missing"])


def test_a_new_name_beside_a_longer_one_is_found_as_a_whole_word(repo):
    """`mail.send` stands in `mail.send.nowhere` as a whole word, `mail.send.now` does not."""
    (repo / "row.py").write_text("mail.send.nowhere = 1\n")
    _commit(repo, "row")
    code, out = check(repo, "`mail.send` (new) and `mail.send.now` (new)\n")
    assert code == 1
    assert [line.split()[1] for line in out if line.startswith("exists:")] == ["mail.send"]


def test_the_tree_is_searched_once_per_kind_of_claim(repo, tmp_path):
    """A pass per missing name kept a large repo's plan check busy for minutes."""
    trace = tmp_path / "trace.log"
    plan = tmp_path / "plan.md"
    plan.write_text(
        "`gone_a` `gone_b` `gone_c`, `fresh_a` (new) `fresh_b` (new) `fresh_c` (new)\n"
    )
    subprocess.run(
        [sys.executable, str(SCRIPT), str(plan), "--ref", "origin/main"],
        cwd=repo,
        env={**os.environ, "GIT_TRACE": str(trace)},
        capture_output=True,
        check=False,
    )
    assert trace.read_text().count("built-in: git grep") == 2


def test_a_failed_search_is_an_error_not_an_absent_name(repo, tmp_path):
    """`ThreadLock (new)` is on main; a git that cannot search must not let it pass."""
    shim = tmp_path / "bin" / "git"
    shim.parent.mkdir()
    real = shutil.which("git")
    shim.write_text(f'#!/bin/sh\n[ "$1" = grep ] && exit 128\nexec {real} "$@"\n')
    shim.chmod(0o755)
    plan = tmp_path / "plan.md"
    plan.write_text("`ThreadLock` (new)\n")
    out = subprocess.run(
        [sys.executable, str(SCRIPT), str(plan), "--ref", "origin/main"],
        cwd=repo,
        env={**os.environ, "PATH": f"{shim.parent}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (out.returncode, out.stderr) == (2, "check-plan-identifiers: git grep failed\n")
