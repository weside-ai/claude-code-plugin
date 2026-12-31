"""accept.py: provenance before download, then the verdict carried onto the board (docs/board.md
§ Acceptance). The fixture verdict is the contract (fixtures/accept/accept_verdict.json)."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import accept  # noqa: E402
import board  # noqa: E402
import crew as crew_mod  # noqa: E402
import ticket_adapter  # noqa: E402
from test_board import NOW, crewed, crewless, jsonl, with_jira  # noqa: E402,F401

VERDICT = json.loads((HERE / "fixtures" / "accept" / "accept_verdict.json").read_text())
RUN_ID = "4242"
TAG = "v1.4.0-rc.2"
SHA = "a" * 40
WORKFLOW = ".github/workflows/release.yml"
RUN = {
    "id": 4242,
    "path": WORKFLOW,
    "event": "push",
    "head_branch": TAG,
    "head_sha": SHA,
    "html_url": "https://example.org/acme/app/actions/runs/4242",
    "repository": {"full_name": "acme/app"},
}


class FakeGh:
    """The `gh` seam with fixed answers; `calls` records every read in order."""

    def __init__(
        self,
        run=None,
        verdict=None,
        artifacts=None,
        tags=None,
        main=None,
        ancestors=None,
        merges=None,
        in_rc=(),
    ):
        self.released = None
        self.merges = merges or {}  # {PR number: its merge commit, None while unmerged}
        self.in_rc = set(in_rc)  # the merge commits the candidate contains
        self.run_meta = copy.deepcopy(RUN if run is None else run)
        self.verdict = copy.deepcopy(VERDICT if verdict is None else verdict)
        self.listed = (
            [{"name": f"staging-receipts-{TAG}", "expired": False}]
            if artifacts is None
            else artifacts
        )
        self.tags = {TAG: SHA} if tags is None else tags
        self.main = {WORKFLOW} if main is None else main
        self.ancestors = {SHA} if ancestors is None else ancestors
        self.calls = []

    def run(self, run_id):
        self.calls.append(("run", run_id))
        return copy.deepcopy(self.run_meta)

    def released_version(self):
        return self.released

    def on_main(self, path):
        self.calls.append(("on_main", path))
        return path in self.main

    def tag_commit(self, tag):
        self.calls.append(("tag_commit", tag))
        return self.tags.get(tag)

    def main_ref(self):
        return "origin/main"

    def is_ancestor(self, sha, of):
        self.calls.append(("is_ancestor", sha, of))
        return sha in (self.ancestors if of == "origin/main" else self.in_rc)

    def merge_commit(self, repo, number):
        self.calls.append(("merge_commit", repo, number))
        return self.merges[number]

    def artifacts(self, run_id):
        self.calls.append(("artifacts", run_id))
        return self.listed

    def download(self, run_id, name, dest):
        self.calls.append(("download", run_id, name))
        path = Path(dest) / "accept.json"
        path.write_text(json.dumps(self.verdict), encoding="utf-8")
        return path


@pytest.fixture
def accepting(crewed):  # noqa: F811 (the fixture imported from test_board)
    """`work` as a git checkout with `.weside/config.json` naming the receipts workflow and the RC
    tag glob; the generic crew (coordinator `otto`, acceptance `tess`, member `ada`, `vic`)."""
    work = crewed / "work"
    (work / ".git").rmdir()
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    (work / ".weside" / "config.json").write_text(
        json.dumps({"acceptance": {"receipts_workflow": WORKFLOW, "rc_tag_glob": "v*-rc.*"}}),
        encoding="utf-8",
    )
    return crewed


def in_review(state_dir, *keys):
    state = board.StateDir(state_dir / "board.json")
    for key in keys:
        state.append_transition({"key": key, "to": "in_review"})


def accept_run(state_dir, gh, adapter=None, now=NOW, extra=()):
    return accept.main(
        ["--board", str(state_dir / "board.json"), "run", "--run-id", RUN_ID, *extra],
        now=now,
        adapter=adapter,
        gh=gh,
    )


def queue(state_dir, gh=None):
    return accept.main(["--board", str(state_dir / "board.json"), "queue"], gh=gh)


def rows(state_dir):
    return jsonl(state_dir / "board-transitions.jsonl")


def log(state_dir):
    return jsonl(state_dir / "board-accept.jsonl")


def carry_of(out):
    last = out.strip().splitlines()[-1]
    assert last.startswith("carry: "), out
    return json.loads(last[len("carry: ") :])


def only(*keys):
    v = copy.deepcopy(VERDICT)
    v["stories"] = [s for s in v["stories"] if s["key"] in keys]
    return v


class TestProvenance:
    @pytest.mark.parametrize(
        "gh, reason",
        [
            (
                lambda: FakeGh(run={**RUN, "path": ".github/workflows/branch.yml"}),
                "not the receipts workflow: .github/workflows/branch.yml",
            ),
            (lambda: FakeGh(main=set()), f"not the receipts workflow: {WORKFLOW}"),
            (
                lambda: FakeGh(run={**RUN, "event": "workflow_dispatch"}),
                f"not a push of an RC tag: workflow_dispatch {TAG}",
            ),
            (
                lambda: FakeGh(run={**RUN, "head_branch": "feat/x"}),
                "not a push of an RC tag: push feat/x",
            ),
            (
                lambda: FakeGh(tags={TAG: "b" * 40}),
                f"head_sha {SHA} is not the commit of {TAG}",
            ),
            (lambda: FakeGh(tags={}), f"head_sha {SHA} is not the commit of {TAG}"),
            (lambda: FakeGh(ancestors=set()), f"head_sha {SHA} of {TAG} is not on origin/main"),
        ],
    )
    def test_a_run_failing_a_condition_is_refused_before_any_download(
        self, accepting, capsys, gh, reason
    ):
        in_review(accepting, "PROJ-1")
        fake, adapter = gh(), ticket_adapter.FakeAdapter()
        assert accept_run(accepting, fake, adapter) == 1
        out, err = capsys.readouterr()
        assert err.strip() == f"refused: run {RUN_ID} {reason}"
        assert not [c for c in fake.calls if c[0] in ("artifacts", "download")]
        assert len(rows(accepting)) == 1 and log(accepting) == [] and adapter.calls == []
        assert "carry:" not in out

    @pytest.mark.parametrize(
        "change, names",
        [({"rc": "v1.4.0-rc.1"}, "v1.4.0-rc.1/4242"), ({"run_id": 4141}, f"{TAG}/4141")],
    )
    def test_a_verdict_naming_another_rc_or_run_is_refused(self, accepting, capsys, change, names):
        in_review(accepting, "PROJ-1")
        adapter = ticket_adapter.FakeAdapter()
        assert accept_run(accepting, FakeGh(verdict={**VERDICT, **change}), adapter) == 1
        out, err = capsys.readouterr()
        assert err.strip() == f"refused: run {RUN_ID} verdict names {names}, run is {TAG}/{RUN_ID}"
        assert len(rows(accepting)) == 1 and adapter.calls == [] and "carry:" not in out

    def test_a_path_with_its_ref_suffix_is_the_workflow(self, accepting):
        in_review(accepting, "PROJ-1")
        gh = FakeGh(run={**RUN, "path": f"{WORKFLOW}@refs/tags/{TAG}"}, verdict=only("PROJ-1"))
        assert accept_run(accepting, gh, ticket_adapter.FakeAdapter()) == 0

    def test_without_the_acceptance_config_it_exits_2_naming_it(self, accepting, capsys):
        (accepting / "work" / ".weside" / "config.json").write_text("{}", encoding="utf-8")
        assert accept_run(accepting, FakeGh()) == 2
        assert "acceptance.receipts_workflow and acceptance.rc_tag_glob not set" in (
            capsys.readouterr().err
        )


class TestExpired:
    @pytest.mark.parametrize(
        "listed",
        [[{"name": f"staging-receipts-{TAG}", "expired": True}], [], [{"name": "other"}]],
    )
    def test_expired_artifact_refuses(self, accepting, capsys, listed):
        in_review(accepting, "PROJ-1")
        gh = FakeGh(artifacts=listed)
        assert accept_run(accepting, gh, ticket_adapter.FakeAdapter()) == 1
        out, err = capsys.readouterr()
        assert err.strip() == f"refused: run {RUN_ID} verdict expired, rerun receipts on the RC"
        assert not [c for c in gh.calls if c[0] == "download"]
        assert len(rows(accepting)) == 1 and log(accepting) == [] and "carry:" not in out


class TestRunDone:
    def test_a_green_entry_moves_once_and_carries_transition_then_comment(self, accepting, capsys):
        with_jira(accepting)
        in_review(accepting, "PROJ-1")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-1"))) == 0
        out = capsys.readouterr().out
        row = rows(accepting)[-1]
        assert {k: row[k] for k in ("key", "from", "to", "via", "rc", "ticket")} == {
            "key": "PROJ-1",
            "from": "in_review",
            "to": "done",
            "via": "receipt",
            "rc": TAG,
            "ticket": "pending",
        }
        ops = carry_of(out)
        assert [(o["op"], o["key"]) for o in ops] == [
            ("transition", "PROJ-1"),
            ("comment", "PROJ-1"),
        ]
        assert ops[0]["status"] == "Done"
        kinds = [line.split(":")[0] for line in ops[1]["text"].splitlines()]
        assert kinds == [
            "Accepted by the receipts job " + TAG + " (https",
            "Oracle",
            "RC suite",
            "Persona",
        ] + ["Observed"] * 2 + ["Not proven"]

    def test_a_second_run_writes_nothing(self, accepting, capsys):
        with_jira(accepting)
        in_review(accepting, "PROJ-1")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-1"))) == 0
        capsys.readouterr()
        before = rows(accepting)
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-1"))) == 0
        out = capsys.readouterr().out
        assert out.strip() == "skip: PROJ-1 already done"
        assert rows(accepting) == before

    def test_a_story_the_board_never_moved_goes_done_and_its_comment_says_so(
        self, accepting, capsys
    ):
        with_jira(accepting)
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-1"))) == 0
        out = capsys.readouterr().out
        [row] = rows(accepting)
        assert (row["key"], row["to"], row["via"]) == ("PROJ-1", "done", "receipt")
        text = carry_of(out)[1]["text"]
        assert text.startswith(board.NO_MOVE) and "\nNot proven: " in text

    def test_a_key_not_in_review_is_refused_and_the_run_goes_on(self, accepting, capsys):
        with_jira(accepting)
        board.StateDir(accepting / "board.json").append_transition(
            {"key": "PROJ-1", "to": "in_progress"}
        )
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-1", "PROJ-5"))) == 1
        out, err = capsys.readouterr()
        assert "board.py move PROJ-1 done: refused: last move is in_progress, not in_review" in err
        assert [r["to"] for r in rows(accepting)] == ["in_progress"]
        assert "carry:" not in out and "hold: PROJ-5" in out


def reviewed(state_dir, key, *prs, to="in_review"):
    board.StateDir(state_dir / "board.json").append_transition({"key": key, "to": to, "pr": prs})


def app_pr(n, repo="acme/app"):
    return f"https://github.com/{repo}/pull/{n}"


class TestPrInCandidate:
    """A commit with the key in the candidate is not the story's PR: `done` waits for the PRs of
    the key's last In Review row."""

    def test_a_pr_missing_in_the_candidate_holds_and_the_next_one_closes(self, accepting, capsys):
        with_jira(accepting)
        reviewed(accepting, "PROJ-1", app_pr(7))
        gh = FakeGh(verdict=only("PROJ-1"), merges={7: "c" * 40})
        assert accept_run(accepting, gh) == 0
        out = capsys.readouterr().out
        assert out.strip() == f"hold: PROJ-1 PR #7 not in {TAG}"
        assert [r["to"] for r in rows(accepting)] == ["in_review"]
        assert ("is_ancestor", "c" * 40, SHA) in gh.calls  # the candidate, not origin/main
        later, sha = "v1.4.0-rc.3", "d" * 40
        gh = FakeGh(
            run={**RUN, "id": 4343, "head_branch": later, "head_sha": sha},
            tags={later: sha},
            ancestors={sha},
            artifacts=[{"name": f"staging-receipts-{later}"}],
            verdict={**only("PROJ-1"), "rc": later, "run_id": 4343},
            merges={7: "c" * 40},
            in_rc={"c" * 40},
        )
        argv = ["--board", str(accepting / "board.json"), "run", "--run-id", "4343"]
        assert accept.main(argv, now=NOW, gh=gh) == 0
        assert (rows(accepting)[-1]["to"], rows(accepting)[-1]["rc"]) == ("done", later)

    def test_an_unmerged_pr_holds(self, accepting, capsys):
        reviewed(accepting, "PROJ-1", app_pr(7))
        gh = FakeGh(verdict=only("PROJ-1"), merges={7: None})
        assert accept_run(accepting, gh, ticket_adapter.FakeAdapter()) == 0
        assert f"hold: PROJ-1 PR #7 not in {TAG}" in capsys.readouterr().out

    def test_every_missing_pr_is_named_and_one_in_the_candidate_is_not(self, accepting, capsys):
        reviewed(accepting, "PROJ-1", app_pr(6), app_pr(7), app_pr(8))
        gh = FakeGh(verdict=only("PROJ-1"), merges={6: "6", 7: "7", 8: "8"}, in_rc={"6"})
        assert accept_run(accepting, gh, ticket_adapter.FakeAdapter()) == 0
        assert f"hold: PROJ-1 PR #7, PR #8 not in {TAG}" in capsys.readouterr().out

    def test_a_pr_of_another_repo_does_not_count(self, accepting):
        reviewed(accepting, "PROJ-1", app_pr(9, "acme/lib"), app_pr(7, "Acme/App"))
        gh = FakeGh(verdict=only("PROJ-1"), merges={7: "7"}, in_rc={"7"})
        assert accept_run(accepting, gh, ticket_adapter.FakeAdapter()) == 0
        assert rows(accepting)[-1]["to"] == "done"
        assert [c[1:] for c in gh.calls if c[0] == "merge_commit"] == [("acme/app", 7)]

    def test_only_the_last_in_review_row_counts(self, accepting):
        """A reopened story: the first PR's row is history, the second one's decides."""
        reviewed(accepting, "PROJ-1", app_pr(6))
        reviewed(accepting, "PROJ-1", to="in_progress")
        reviewed(accepting, "PROJ-1", app_pr(7))
        gh = FakeGh(verdict=only("PROJ-1"), merges={7: "7"}, in_rc={"7"})
        assert accept_run(accepting, gh, ticket_adapter.FakeAdapter()) == 0
        assert rows(accepting)[-1]["to"] == "done"

    def test_a_done_story_and_a_callers_hold_read_no_pr(self, accepting, capsys):
        reviewed(accepting, "PROJ-1", app_pr(7))
        reviewed(accepting, "PROJ-1", to="done")
        reviewed(accepting, "PROJ-6", app_pr(8))
        gh = FakeGh(verdict=only("PROJ-1", "PROJ-6"))
        extra = ("--hold", "PROJ-6=operator step open")
        assert accept_run(accepting, gh, ticket_adapter.FakeAdapter(), extra=extra) == 0
        out = capsys.readouterr().out
        assert "skip: PROJ-1 already done" in out and "hold: PROJ-6 operator step open" in out
        assert not [c for c in gh.calls if c[0] == "merge_commit"]


class TestMergeCommit:
    """The real seam: an open PR's `merge_commit_sha` is GitHub's test merge, no merge commit."""

    @pytest.mark.parametrize("merged, want", [(True, "c" * 40), (False, None)])
    def test_only_a_merged_pr_has_one(self, monkeypatch, merged, want):
        gh = accept.Gh()
        answer = {"merged": merged, "merge_commit_sha": "c" * 40}
        monkeypatch.setattr(
            gh, "_api", lambda path, _what: {"repos/acme/app/pulls/7": answer}[path]
        )
        assert gh.merge_commit("acme/app", 7) == want

    def test_the_receipts_workflow_is_read_on_the_default_branch(self, tmp_path):
        """Red arm: a repo on `develop` had no `origin/main` to hold it."""

        def git(*a):
            argv = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a]
            subprocess.run(argv, capture_output=True, text=True, check=True)

        git("init", "-q")
        (tmp_path / "r.yml").write_text("on: push\n")
        git("add", "r.yml")
        git("commit", "-q", "-m", "a")
        gh = accept.Gh(cwd=tmp_path)
        with pytest.raises(accept.AcceptError, match="git remote set-head origin -a"):
            gh.on_main("r.yml")
        git("update-ref", "refs/remotes/origin/develop", "HEAD")
        git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        assert gh.main_ref() == "origin/develop"
        assert gh.on_main("r.yml") and not gh.on_main("other.yml")

    def test_is_ancestor_asks_the_named_commit(self, tmp_path):
        def git(*a):
            argv = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *a]
            done = subprocess.run(argv, capture_output=True, text=True, check=True)
            return done.stdout.strip()

        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", "a")
        first = git("rev-parse", "HEAD")
        git("commit", "-q", "--allow-empty", "-m", "b")
        second = git("rev-parse", "HEAD")
        gh = accept.Gh(cwd=tmp_path)
        assert gh.is_ancestor(first, second) and not gh.is_ancestor(second, first)
        assert not gh.is_ancestor("e" * 40, second)  # a commit this clone never fetched


class TestWalkQueue:
    def test_a_walk_stays_in_review_and_is_queued_once_across_rcs(self, accepting, capsys):
        with_jira(accepting)
        in_review(accepting, "PROJ-2")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-2"))) == 0
        out = capsys.readouterr().out
        assert "carry:" not in out and len(rows(accepting)) == 1
        [line] = log(accepting)
        assert {k: line[k] for k in ("rc", "key", "outcome", "acs", "persona", "screen")} == {
            "rc": TAG,
            "key": "PROJ-2",
            "outcome": "walk",
            "acs": ["AC4"],
            "persona": "paid-user",
            "screen": "Settings",
        }
        assert queue(accepting) == 0
        assert capsys.readouterr().out.strip() == f"PROJ-2 AC4 paid-user · Settings (rc {TAG})"
        later = {**only("PROJ-2"), "rc": "v1.4.0-rc.3", "run_id": 4343}
        gh = FakeGh(
            run={**RUN, "id": 4343, "head_branch": "v1.4.0-rc.3"},
            tags={"v1.4.0-rc.3": SHA},
            artifacts=[{"name": "staging-receipts-v1.4.0-rc.3"}],
            verdict=later,
        )
        assert (
            accept.main(
                ["--board", str(accepting / "board.json"), "run", "--run-id", "4343"],
                now=NOW,
                gh=gh,
            )
            == 0
        )
        assert f"skip: PROJ-2 walk already queued (rc {TAG})" in capsys.readouterr().out
        assert len(log(accepting)) == 1

    def test_a_done_row_closes_the_queue_line(self, accepting, capsys):
        in_review(accepting, "PROJ-2")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-2"))) == 0
        path = accepting / "c.md"
        path.write_text("Walked it.\nNot proven: the small screen", encoding="utf-8")
        assert (
            board.main(
                [
                    "--board",
                    str(accepting / "board.json"),
                    "move",
                    "PROJ-2",
                    "done",
                    "--comment-file",
                    str(path),
                ],
                now=NOW,
            )
            == 0
        )
        capsys.readouterr()
        assert queue(accepting) == 0
        assert capsys.readouterr().out.strip() == "queue: empty"


def walked(state_dir, key, *argv, adapter=None):
    return accept.main(
        ["--board", str(state_dir / "board.json"), "walked", key, *argv],
        now=NOW,
        adapter=adapter,
    )


class TestDoneThenWalk:
    """Done comes from the RC, the walk follows it in the queue."""

    def test_a_fast_lane_story_moves_on_the_green_rc_suite(self, accepting):
        with_jira(accepting)
        in_review(accepting, "PROJ-6")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-6"))) == 0
        assert rows(accepting)[-1]["to"] == "done" and log(accepting) == []

    def test_done_with_a_walk_moves_and_queues_the_walk_once(self, accepting, capsys):
        with_jira(accepting)
        in_review(accepting, "PROJ-7")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-7"))) == 0
        out = capsys.readouterr().out
        assert rows(accepting)[-1]["to"] == "done"
        assert f"walk: PROJ-7 AC2 new-user · Onboarding (rc {TAG})" in out
        assert [(o["op"], o["key"]) for o in carry_of(out)] == [
            ("transition", "PROJ-7"),
            ("comment", "PROJ-7"),
        ]
        [line] = log(accepting)
        assert (line["outcome"], line["after_done"], line["acs"]) == ("walk", True, ["AC2"])
        assert queue(accepting) == 0
        assert capsys.readouterr().out.strip() == f"PROJ-7 AC2 new-user · Onboarding (rc {TAG})"
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-7"))) == 0
        assert capsys.readouterr().out.strip() == "skip: PROJ-7 already done"
        assert len(log(accepting)) == 1

    def test_a_rerun_after_a_done_without_its_walk_line_queues_it(self, accepting, capsys):
        """A run that stopped between the Done row and the walk line loses no walk."""
        board.StateDir(accepting / "board.json").append_transition(
            {"key": "PROJ-7", "to": "done", "rc": TAG}
        )
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-7"))) == 0
        out = capsys.readouterr().out
        assert "skip: PROJ-7 already done" in out and "walk: PROJ-7 AC2" in out
        assert [x["outcome"] for x in log(accepting)] == ["walk"]

    @pytest.mark.parametrize("row", [{"to": "done"}, {"to": "done", "rc": "v1.4.0-rc.1"}])
    def test_a_story_done_before_this_rc_gets_no_new_walk(self, accepting, capsys, row):
        board.StateDir(accepting / "board.json").append_transition({"key": "PROJ-7", **row})
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-7"))) == 0
        assert capsys.readouterr().out.strip() == "skip: PROJ-7 already done"
        assert log(accepting) == []

    def test_a_hold_earlier_on_the_same_rc_does_not_drop_the_walk(self, accepting, capsys):
        """Receipts rerun on one RC: first hold, then done with a walk."""
        in_review(accepting, "PROJ-7")
        held = only("PROJ-7")
        held["stories"][0].update(verdict="hold", reason="net not green")
        assert accept_run(accepting, FakeGh(verdict=held)) == 0
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-7"))) == 0
        assert "walk: PROJ-7 AC2" in capsys.readouterr().out
        assert [x["outcome"] for x in log(accepting)] == ["hold", "walk"]

    def test_walked_closes_the_walk_and_carries_its_comment(self, accepting, capsys):
        with_jira(accepting)
        in_review(accepting, "PROJ-7")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-7"))) == 0
        capsys.readouterr()
        path = accepting / "w.md"
        path.write_text("Walked Onboarding as new-user.\nNot proven: the small screen")
        assert walked(accepting, "PROJ-7", "--comment-file", str(path)) == 0
        out = capsys.readouterr().out
        assert out.splitlines()[0] == f"walked: PROJ-7 (rc {TAG})"
        assert [(o["op"], o["key"]) for o in carry_of(out)] == [("comment", "PROJ-7")]
        assert [x["outcome"] for x in log(accepting)] == ["walk", "walked"]
        assert queue(accepting) == 0
        assert capsys.readouterr().out.strip() == "queue: empty"
        assert rows(accepting)[-1]["to"] == "done"

    def test_walked_refuses_without_an_open_walk_or_a_not_proven_line(self, accepting, capsys):
        path = accepting / "w.md"
        path.write_text("Walked it.\nNot proven: the small screen")
        assert walked(accepting, "PROJ-7", "--comment-file", str(path)) == 1
        assert "accept.py walked PROJ-7: refused: no open walk" in capsys.readouterr().err
        in_review(accepting, "PROJ-7")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-7"))) == 0
        capsys.readouterr()
        path.write_text("Walked it, all fine.")
        assert walked(accepting, "PROJ-7", "--comment-file", str(path)) == 1
        assert "has no line `Not proven: <what>`" in capsys.readouterr().err
        assert [x["outcome"] for x in log(accepting)] == ["walk"]


class TestWalkVerdict:
    def test_walked_refuses_the_walk_of_a_walk_verdict(self, accepting, capsys):
        """A `walk` verdict holds no Done: its walk stays queued until a later RC's `done`."""
        in_review(accepting, "PROJ-2")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-2"))) == 0
        capsys.readouterr()
        path = accepting / "w.md"
        path.write_text("Walked.\nNot proven: the small screen")
        assert walked(accepting, "PROJ-2", "--comment-file", str(path)) == 1
        err = capsys.readouterr().err
        assert "accept.py walked PROJ-2: refused: a walk verdict" in err
        assert [x["outcome"] for x in log(accepting)] == ["walk"]


class TestRedAndHold:
    @pytest.mark.parametrize(
        "owner, member", [("vic", "vic"), (None, "otto"), ("nobody", "otto"), ("Ada", "ada")]
    )
    def test_red_stays_in_review_and_routes_its_finding(self, accepting, capsys, owner, member):
        in_review(accepting, "PROJ-3")
        verdict = only("PROJ-3")
        verdict["stories"][0]["owner"] = owner
        assert accept_run(accepting, FakeGh(verdict=verdict)) == 0
        out = capsys.readouterr().out
        assert out.strip() == f"route: {member} PROJ-3 AC2-refund FAIL — 500 on POST /refund"
        [line] = log(accepting)
        assert (line["outcome"], line["owner"], line["finding"]) == (
            "red",
            member,
            "AC2-refund FAIL — 500 on POST /refund",
        )
        assert [r["to"] for r in rows(accepting)] == ["in_review"]

    @pytest.mark.parametrize(
        "reason",
        [
            "no plan",
            "AC2 has no oracle marker",
            "AC1 receipt check SKIP",
            "AC1 receipt check PLANNED",
            "no Not proven line",
        ],
    )
    def test_hold_names_its_reason_and_logs_it(self, accepting, capsys, reason):
        in_review(accepting, "PROJ-5")
        verdict = only("PROJ-5")
        verdict["stories"][0]["reason"] = reason
        assert accept_run(accepting, FakeGh(verdict=verdict)) == 0
        assert capsys.readouterr().out.strip() == f"hold: PROJ-5 {reason}"
        assert [(x["outcome"], x["reason"]) for x in log(accepting)] == [("hold", reason)]
        assert [r["to"] for r in rows(accepting)] == ["in_review"]

    def test_a_caller_hold_keeps_a_done_verdict_in_review_until_a_run_without_it(
        self, accepting, capsys
    ):
        in_review(accepting, "PROJ-1")
        verdict = only("PROJ-1")
        assert verdict["stories"][0]["verdict"] == "done"
        hold = ["--hold", "PROJ-1=operator step backfill (staging) not marked done"]
        assert accept_run(accepting, FakeGh(verdict=verdict), extra=hold) == 0
        out = capsys.readouterr().out
        assert "hold: PROJ-1 operator step backfill (staging) not marked done" in out
        assert [r["to"] for r in rows(accepting)] == ["in_review"]
        assert accept_run(accepting, FakeGh(verdict=verdict)) == 0
        assert [r["to"] for r in rows(accepting)] == ["in_review", "done"]

    def test_a_hold_naming_no_entry_refuses_before_anything_moves(self, accepting, capsys):
        in_review(accepting, "PROJ-1")
        hold = ["--hold", "PROJ-21=meant PROJ-1"]
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-1")), extra=hold) == 1
        assert "refused: --hold PROJ-21 names no entry of this RC" in capsys.readouterr().err
        assert [r["to"] for r in rows(accepting)] == ["in_review"]

    @pytest.mark.parametrize("value", ["PROJ-1", "=reason", "PROJ-1="])
    def test_a_hold_without_key_or_reason_refuses(self, accepting, capsys, value):
        in_review(accepting, "PROJ-1")
        assert accept_run(accepting, FakeGh(verdict=only("PROJ-1")), extra=["--hold", value]) == 2
        assert "is not KEY=REASON" in capsys.readouterr().err
        assert [r["to"] for r in rows(accepting)] == ["in_review"]

    def test_a_rerun_logs_red_and_hold_once_per_rc(self, accepting, capsys):
        in_review(accepting, "PROJ-3", "PROJ-5")
        for _ in range(2):
            assert accept_run(accepting, FakeGh(verdict=only("PROJ-3", "PROJ-5"))) == 0
        assert "skip: PROJ-3 red already recorded for" in capsys.readouterr().out
        assert [x["key"] for x in log(accepting)] == ["PROJ-3", "PROJ-5"]

    def test_the_whole_fixture_in_one_run(self, accepting, capsys):
        with_jira(accepting)
        in_review(accepting, "PROJ-1", "PROJ-2", "PROJ-3", "PROJ-5", "PROJ-6", "PROJ-7")
        assert accept_run(accepting, FakeGh()) == 0
        out = capsys.readouterr().out.strip().splitlines()
        assert out[-1].startswith("carry: ")
        assert sum(1 for line in out if line.startswith("carry:")) == 1
        assert [(x["key"], x["outcome"]) for x in log(accepting)] == [
            ("PROJ-2", "walk"),
            ("PROJ-3", "red"),
            ("PROJ-5", "hold"),
            ("PROJ-7", "walk"),
        ]
        assert [(o["op"], o["key"]) for o in carry_of("\n".join(out))] == [
            (op, key) for key in ("PROJ-1", "PROJ-6", "PROJ-7") for op in ("transition", "comment")
        ]


class TestGhSeam:
    def test_tag_commit_prefers_the_peeled_line(self, monkeypatch):
        out = f"{'c' * 40}\trefs/tags/{TAG}\n{SHA}\trefs/tags/{TAG}^{{}}\n"
        monkeypatch.setattr(
            accept.Gh,
            "_out",
            lambda _self, argv, _what: subprocess.CompletedProcess(argv, 0, out, ""),
        )
        assert accept.Gh().tag_commit(TAG) == SHA

    def test_an_annotated_tag_asks_for_the_peeled_line(self, monkeypatch):
        """The remote lists `<tag>^{}` only when a pattern asks for it."""
        refs = {f"refs/tags/{TAG}": "c" * 40, f"refs/tags/{TAG}^{{}}": SHA}

        def fake(_self, argv, _what):
            wanted = argv[argv.index("origin") + 1 :]
            out = "".join(f"{sha}\t{ref}\n" for ref, sha in refs.items() if ref in wanted)
            return subprocess.CompletedProcess(argv, 0, out, "")

        monkeypatch.setattr(accept.Gh, "_out", fake)
        assert accept.Gh().tag_commit(TAG) == SHA

    def test_a_lightweight_tag_is_its_own_commit(self, monkeypatch):
        out = f"{SHA}\trefs/tags/{TAG}\n"
        monkeypatch.setattr(
            accept.Gh,
            "_out",
            lambda _self, argv, _what: subprocess.CompletedProcess(argv, 0, out, ""),
        )
        assert accept.Gh().tag_commit(TAG) == SHA


def test_without_board_queue_reads_the_crews_board(crewed, capsys, monkeypatch):  # noqa: F811
    """A second crew's /we:accept reads its own <stem>-accept.jsonl, never the default board's."""
    monkeypatch.setattr(board, "DEFAULT_BOARD", str(crewed / "board.json"))
    crew_file = crewed / "work" / ".weside" / "crew.json"
    data = json.loads(crew_file.read_text())
    data["board"] = {**(data.get("board") or {}), "file": "../../acme-board.json"}
    crew_file.write_text(json.dumps(data))
    walk = {"rc": "v1", "outcome": "walk", "acs": ["AC1"], "persona": "p", "screen": "s"}
    (crewed / "board-accept.jsonl").write_text(json.dumps({**walk, "key": "PROJ-1"}) + "\n")
    (crewed / "acme-board-accept.jsonl").write_text(json.dumps({**walk, "key": "PROJ-7"}) + "\n")
    assert accept.main(["queue"]) == 0
    assert capsys.readouterr().out.strip() == "PROJ-7 AC1 p · s (rc v1)"


def test_run_on_a_board_another_crew_stamped_is_refused(crewed, capsys, monkeypatch):  # noqa: F811
    """Review 09.11.: accept writes the board family like board.py does, so the same crew guard."""
    target = crewed / "board.json"
    monkeypatch.setattr(board, "DEFAULT_BOARD", str(target))
    target.write_text("{}")
    crew_mod.write_stamp(target, "acme/other-crew")
    assert accept.main(["--board", str(target), "run", "--run-id", "1"]) == 3
    assert "acme/other-crew" in capsys.readouterr().err


def test_the_carry_line_stays_last_when_stderr_joins_stdout():
    """A3 (Smoketest 12.12.): a caller that reads `2>&1` found the stderr note behind the
    `carry:` JSON, so `json.loads` of the last line failed."""
    code = (
        "import board, ticket_adapter as t;"
        "board._print_carry([t.CarryOp('comment', 'PROJ-1', 'x' * 20000)])"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(Path(accept.__file__).parent),
        env={"PYTHONUNBUFFERED": "1", "PATH": "/usr/bin:/bin"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=True,
    )
    ops = carry_of(done.stdout)
    assert ops == [{"op": "comment", "key": "PROJ-1", "text": "x" * 20000}]
    assert "the ticket is not changed yet" in done.stdout


MARKDOWN_ENTRY = {
    "oracles": {"ci": [4]},
    "ci_tests": {"4": "app/(auth)/__tests__/mfa.test.tsx"},
    "checks": [{"ac": 4, "persona": "p", "status": "PASS", "observed": "ran __init__.py, fine"}],
    "not_proven": "the `__main__` guard and __tests__/x.ts on a device.",
}


class TestDoneCommentMarkdown:
    """A2 (Smoketest 11.12.): the ticketing system reads the comment as Markdown, so a bare
    `__tests__` turned bold and the path lost its underscores."""

    ENTRY = MARKDOWN_ENTRY

    def test_a_ci_test_path_is_inline_code(self):
        text = board.done_comment(self.ENTRY, "v1-rc.1", "https://ci/run/1")
        assert "Oracle: ci AC4 (`app/(auth)/__tests__/mfa.test.tsx`)" in text

    def test_a_dunder_word_in_free_text_is_inline_code_and_code_spans_stay(self):
        text = board.done_comment(self.ENTRY, "v1-rc.1", "https://ci/run/1")
        assert "Observed: AC4 PASS — ran `__init__.py`, fine" in text
        assert "Not proven: the `__main__` guard and `__tests__/x.ts` on a device." in text


@pytest.mark.parametrize(
    ("tags", "listed"),
    [("abc\trefs/tags/v1.2.0\n", False), ("abc\trefs/tags/v1.1.0\n", True), ("", True)],
)
def test_a_walk_lapses_with_the_prod_release_of_its_rc(accepting, capsys, tags, listed):
    log = accept.Log(board.StateDir(accepting / "board.json"))
    log.append({"rc": "v1.2.0-rc.1", "key": "PROJ-1", "outcome": "walk", "acs": ["AC1"]})

    class Tags(accept.Gh):
        def _out(self, argv, _what):
            return subprocess.CompletedProcess(argv, 0, tags, "")

    assert queue(accepting, Tags()) == 0
    assert ("PROJ-1" in capsys.readouterr().out) is listed
    assert len(log.lines()) == 1
