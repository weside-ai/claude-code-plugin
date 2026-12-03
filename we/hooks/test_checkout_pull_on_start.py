#!/usr/bin/env python3
"""The checkout pull moves a clean default-branch checkout forward and says why it did not.

Run with: python3 -m pytest -q we/hooks/test_checkout_pull_on_start.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import checkout_pull_on_start as hook


def sh(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def commit(repo: Path, name: str):
    (repo / name).write_text(name)
    sh(repo, "add", name)
    sh(repo, "commit", "-qm", name)


@pytest.fixture
def pair(tmp_path):
    """A checkout one commit behind its origin's `main`."""
    origin = tmp_path / "origin.git"
    sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    sh(tmp_path, "clone", "-q", str(origin), str(work))
    sh(work, "checkout", "-q", "-b", "main")
    commit(work, "a")
    sh(work, "push", "-q", "origin", "main")
    other = tmp_path / "other"
    sh(tmp_path, "clone", "-q", str(origin), str(other))
    commit(other, "b")
    sh(other, "push", "-q", "origin", "main")
    return work


def head(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=False
    ).stdout.strip()


def test_clean_main_is_pulled_forward(pair):
    assert hook.run(pair) is None
    assert (pair / "b").exists()


def test_up_to_date_is_silent(pair):
    hook.run(pair)
    assert hook.run(pair) is None


def test_dirty_tree_is_not_pulled_and_reported(pair):
    (pair / "a").write_text("changed")
    before = head(pair)
    line = hook.run(pair)
    assert line == "Checkout 1 commits behind main, not pulled: uncommitted changes"
    assert head(pair) == before


def test_other_branch_is_not_pulled_and_reported(pair):
    sh(pair, "checkout", "-q", "-b", "feature")
    before = head(pair)
    line = hook.run(pair)
    assert line == "Checkout 1 commits behind main, not pulled: HEAD on feature"
    assert head(pair) == before


def test_index_lock_is_not_pulled_and_reported(pair):
    (pair / ".git" / "index.lock").write_text("")
    before = head(pair)
    line = hook.run(pair)
    assert "not pulled: index.lock" in line
    assert head(pair) == before


def test_linked_worktree_on_feature_branch_is_left_alone(pair, tmp_path):
    tree = tmp_path / "tree"
    sh(pair, "worktree", "add", "-q", "-b", "feat", str(tree))
    assert hook.run(tree) is None


def test_diverged_main_reports_no_fast_forward(pair):
    commit(pair, "local")
    line = hook.run(pair)
    assert line.endswith("not pulled: not a fast-forward")


def test_unreachable_origin_gives_up_silently(pair):
    sh(pair, "remote", "set-url", "origin", str(pair.parent / "gone.git"))
    assert hook.run(pair) is None


def test_config_opt_out_leaves_the_checkout_alone(pair):
    (pair / ".weside").mkdir()
    (pair / ".weside" / "config.json").write_text('{"checkout_pull": false}')
    before = head(pair)
    assert hook.run(pair) is None
    assert head(pair) == before
