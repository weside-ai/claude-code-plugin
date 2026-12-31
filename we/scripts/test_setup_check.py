"""setup_check.py: what setup tells about a repo's default branch, its GitHub settings and what it lacks.

Each case is a throwaway repo; `gh` is a fake that answers per path and records every call.

Run: `python3 -m pytest -q we/scripts/test_setup_check.py`
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("setup_check.py")
SLUG = "acme/shop"
SETTINGS = f"https://github.com/{SLUG}/settings"
OPEN = {
    "default_branch": "develop",
    "allow_auto_merge": True,
    "allow_merge_commit": True,
    "allow_squash_merge": True,
    "allow_rebase_merge": True,
}
# answers by path; {"fail": text} is a gh error with that text on stderr
FAKE_GH = """#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
answer = json.load(open(os.environ["FAKE_GH"])).get(args[1], {{"fail": "gh: Not Found (HTTP 404)"}})
if isinstance(answer, dict) and "fail" in answer:
    sys.exit(answer["fail"])
print(answer if isinstance(answer, str) else json.dumps(answer))
"""


def git(at: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=at, check=True, capture_output=True, text=True)
    return done.stdout


class World:
    """A repo with a crew-less working tree, a bare origin behind a github.com address, a fake gh."""

    def __init__(self, tmp: Path):
        self.tmp, self.root = tmp, tmp / "shop"
        self.log = tmp / "gh.log"
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH.format(python=sys.executable))
        gh.chmod(0o755)
        self.path = f"{bin_dir}:/usr/bin:/bin"
        self.answers: dict = {}
        git(tmp, "init", "-q", "-b", "develop", "shop")
        git(self.root, "config", "user.email", "t@example.com")
        git(self.root, "config", "user.name", "t")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "first")

    def origin(self, push: bool = True, head: str = "develop", there: bool = True) -> World:
        bare = self.tmp / "origin.git"
        if there:
            git(self.tmp, "init", "-q", "--bare", "-b", head, "origin.git")
        git(self.root, "config", f"url.file://{bare}.insteadOf", f"https://github.com/{SLUG}.git")
        git(self.root, "remote", "add", "origin", f"https://github.com/{SLUG}.git")
        if push:
            git(self.root, "push", "-q", "origin", "develop")
        return self

    def github(self, repo: object = None, required: object = "", workflows: object = 1) -> World:
        base = f"repos/{SLUG}"
        self.answers = {
            base: {**OPEN, **repo}
            if isinstance(repo, dict) and "fail" not in repo
            else repo or OPEN,
            f"{base}/rules/branches/develop": required,
            f"{base}/branches/develop": "",
        }
        if workflows:
            self.answers[f"{base}/contents/.github/workflows?ref=develop"] = workflows
        return self

    def write(self, rel: str, content: object) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content))

    def run(self, verb: str) -> dict:
        (self.tmp / "answers.json").write_text(json.dumps(self.answers))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("WE_", "WESIDE_", "GH_"))}
        env.update(
            HOME=str(self.tmp),
            PATH=self.path,
            WE_STATE_DIR=str(self.tmp / "state"),
            FAKE_GH=str(self.tmp / "answers.json"),
            FAKE_GH_LOG=str(self.log),
        )
        cmd = [sys.executable, str(SCRIPT), verb]
        done = subprocess.run(
            cmd, cwd=self.root, env=env, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)


@pytest.fixture()
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_a_repo_with_everything_on_has_nothing_to_say(world: World) -> None:
    out = world.origin().github(required="unit tests").run("repo")
    assert out == {
        "default_branch": "develop",
        "stop": None,
        "github": [],
        "merge_method": "merge",
    }


def test_every_setting_that_is_off_is_named_with_its_place(world: World) -> None:
    off = {"allow_auto_merge": False, "allow_merge_commit": False}
    out = world.origin().github(off).run("repo")
    assert out["github"] == [
        {"id": "auto_merge_off", "link": SETTINGS},
        {"id": "no_required_check", "link": f"{SETTINGS}/branches"},
        {"id": "merge_commits_off", "link": SETTINGS, "method": "squash"},
    ]
    assert out["merge_method"] == "squash"


def test_only_rebase_is_left(world: World) -> None:
    off = {"allow_merge_commit": False, "allow_squash_merge": False}
    out = world.origin().github(off, required="unit").run("repo")
    assert out["merge_method"] == "rebase"
    assert out["github"][0]["method"] == "rebase"


def test_a_repo_without_any_check_hears_that_and_not_the_link(world: World) -> None:
    out = world.origin().github(workflows=None).run("repo")
    assert out["github"] == [{"id": "no_checks"}]


def test_a_check_from_outside_github_actions_is_a_check(world: World) -> None:
    assert world.origin().github(required="jenkins", workflows=None).run("repo")["github"] == []


def test_a_field_the_account_may_not_see_is_unread_never_fine(world: World) -> None:
    hidden = dict.fromkeys(k for k in OPEN if k.startswith("allow_"))
    out = world.origin().github(hidden, required="unit").run("repo")
    assert [(line["id"], line["setting"]) for line in out["github"]] == [
        ("unread", "auto-merge"),
        ("unread", "merge commits"),
    ]
    assert all(line["reason"] for line in out["github"])
    assert out["merge_method"] is None


def test_checks_that_cannot_be_read_carry_ghs_reason(world: World) -> None:
    denied = {"fail": "gh: Upgrade to GitHub Pro (HTTP 403)"}
    out = world.origin().github(required=denied, workflows=denied).run("repo")
    assert out["github"] == [
        {"id": "unread", "setting": "required checks", "reason": denied["fail"]},
        {"id": "unread", "setting": "workflows", "reason": denied["fail"]},
    ]


@pytest.mark.parametrize("how", ["no gh", "not signed in", "not found"])
def test_without_an_answer_from_github_setup_goes_on(world: World, how: str) -> None:
    world.origin().github({"fail": f"gh: {how}"})
    if how == "no gh":
        (world.tmp / "bin" / "gh").unlink()
        world.path = _path_without_gh(world.tmp)
    out = world.run("repo")
    assert (out["default_branch"], out["stop"], out["merge_method"]) == ("develop", None, None)
    (line,) = out["github"]
    assert (line["id"], line["setting"]) == ("unread", "the GitHub settings")
    assert line["reason"] == ("gh is not installed" if how == "no gh" else f"gh: {how}")


def _path_without_gh(tmp: Path) -> str:
    only = tmp / "only"
    only.mkdir()
    for name in ("git", "bash", "sh", "env"):
        found = subprocess.run(
            ["/bin/sh", "-c", f"command -v {name}"], capture_output=True, text=True, check=False
        )
        (only / name).symlink_to(found.stdout.strip())
    return str(only)


def test_an_origin_elsewhere_is_unread(world: World) -> None:
    git(world.tmp, "init", "-q", "--bare", "-b", "develop", "there.git")
    git(world.root, "remote", "add", "origin", f"file://{world.tmp}/there.git")
    git(world.root, "push", "-q", "origin", "develop")
    out = world.run("repo")
    assert out["default_branch"] == "develop"
    assert [line["id"] for line in out["github"]] == ["unread"]
    assert not world.log.exists()


def test_a_repo_without_an_address_goes_on_with_its_own_branch(world: World) -> None:
    out = world.run("repo")
    assert (out["default_branch"], out["stop"]) == ("develop", None)
    assert out["github"][0]["reason"] == "this repo has no origin"


def test_an_unknown_default_branch_stops_and_the_command_fixes_it(world: World) -> None:
    """Origin's HEAD names a branch that was never pushed, and nothing here is called main or master."""
    world.origin(head="gone").github({"fail": "gh: not signed in"})
    out = world.run("repo")
    assert out["default_branch"] is None
    assert out["stop"]["reason"]
    subprocess.run(out["stop"]["command"], shell=True, cwd=world.root, check=True)
    assert world.run("repo")["default_branch"] == "develop"


def test_an_origin_without_a_branch_stops_and_the_push_fixes_it(world: World) -> None:
    world.origin(push=False).github({"fail": "gh: not signed in"})
    out = world.run("repo")
    assert out["stop"] == {
        "reason": "origin has no branch yet",
        "command": "git push -u origin develop",
    }
    subprocess.run(out["stop"]["command"], shell=True, cwd=world.root, check=True)
    assert world.run("repo")["default_branch"] == "develop"


def test_an_origin_that_does_not_answer_stops(world: World) -> None:
    world.origin(push=False, there=False).github({"fail": "gh: not signed in"})
    out = world.run("repo")
    assert out["stop"] == {
        "reason": "origin does not answer",
        "command": "git fetch origin && git remote set-head origin -a",
    }


def test_it_only_reads(world: World) -> None:
    before = git(world.origin().root, "for-each-ref")
    world.github().run("repo")
    assert git(world.root, "for-each-ref") == before
    calls = [json.loads(line) for line in world.log.read_text().splitlines()]
    assert calls
    for call in calls:  # `gh api <path>` sends GET as long as no method and no field is named
        assert call[0] == "api"
        assert not {"-X", "--method", "-f", "-F", "--field", "--raw-field", "--input"} & set(call)


CREW = {
    "version": 2,
    "roles": dict.fromkeys(
        ("product", "architecture", "acceptance", "machinery", "coordinator", "escalation", "hr"),
        "ann",
    ),
    "members": {"ann": {"name": "Ann", "title": "all of it"}},
}


def test_the_closing_list_names_what_is_not_there(world: World) -> None:
    world.write(".weside/crew.json", CREW)
    out = world.run("missing")["missing"]
    assert [line["part"] for line in out][:4] == [
        "receipts job",
        "review comment format",
        "account switcher",
        "sampler",
    ]
    keys = {line["part"]: line["role"] for line in out if "role" in line}
    assert keys["roles.security"] == "security"
    assert keys["files.goals"] == "product"
    assert keys["release.runbook"] == "acceptance"
    assert keys["launch.worker"] == "master"
    assert all(line["without"] for line in out)


def test_what_is_there_is_not_listed(world: World) -> None:
    world.write(".weside/goals.md", "# Goals\n")
    world.write(
        ".weside/crew.json",
        {
            **CREW,
            "roles": {**CREW["roles"], "security": "ann"},
            "files": {"goals": ".weside/goals.md"},
            "release": {"runbook": "docs/release.md"},
            "flow": {"log_dir": "/tmp/flow", "main_state_command": "true"},
            "oracles": {"receipt_check": "true"},
            "acceptance": {"mock_persona": "Mo"},
            "launch": {"restore": "true"},
        },
    )
    world.write(
        ".weside/config.json",
        {
            "acceptance": {"receipts_workflow": ".github/workflows/rc.yml", "rc_tag_glob": "v*"},
            "agents": {"worker_launch": "claude --bg {brief}"},
        },
    )
    world.write(".github/workflows/review.yml", "prompt: end with <!-- VERDICT:LEVEL -->\n")
    switcher = world.tmp / "bin" / "cswap"
    switcher.write_text("#!/bin/sh\n")
    switcher.chmod(0o755)
    assert world.run("missing") == {"missing": []}


def test_the_ticket_query_is_missed_only_with_jira(world: World) -> None:
    def parts() -> list[str]:
        return [line["part"] for line in world.run("missing")["missing"]]

    world.write(".weside/crew.json", CREW)
    assert "flow.tickets_jql" not in parts()
    world.write(".weside/crew.json", {**CREW, "board": {"ticketing": "jira"}})
    assert "flow.tickets_jql" in parts()


def test_a_repo_without_a_crew_of_its_own_hears_nothing_of_crew_keys(world: World) -> None:
    parts = [line["part"] for line in world.run("missing")["missing"]]
    assert parts == ["receipts job", "review comment format", "account switcher"]


@pytest.mark.parametrize("broken", [".weside/crew.json", ".weside/config.json"])
def test_a_file_that_cannot_be_read_is_said(world: World, broken: str) -> None:
    world.write(broken, "{")
    out = world.run("missing")
    assert [line["file"] for line in out["unread"]] == [broken]
    assert "receipts job" not in [m["part"] for m in out["missing"]] or "config" not in broken
