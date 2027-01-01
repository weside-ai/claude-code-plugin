"""risk_paths.py: the plugin repo classifies its own brake changes, rules from the default branch only.

Each case builds a throwaway repo whose `refs/remotes/origin/main` carries this checkout's
`.weside/risk-paths`; `HEAD` carries the fixture change. No network.

Run: `python3 -m pytest -q we/scripts/test_risk_paths.py`
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("risk_paths.py")
RULES = Path(__file__).resolve().parents[2] / ".weside" / "risk-paths"


def _brake_paths() -> list[str]:
    """Every `path` line of the plugin's [brake-change] section, `.weside/risk-paths` first (the
    fixture writes it from the rules). A `json` rule names a key, not a file: CODEOWNERS cannot
    hold it, so the classifier alone carries it."""
    paths, section = [], None
    for raw in RULES.read_text().splitlines():
        line = raw.strip()
        if line.startswith("["):
            section = line
        elif section == "[brake-change]" and line.startswith("path "):
            paths.append(line.split(None, 1)[1])
    return sorted(paths, key=lambda rel: rel != ".weside/risk-paths")


BRAKE = _brake_paths()


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


def write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def commit(repo: Path, msg: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)
    return git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "t@example.invalid")
    git(tmp_path, "config", "user.name", "t")
    write(tmp_path, ".weside/risk-paths", RULES.read_text())
    write(tmp_path, "README.md", "x\n")
    for rel in BRAKE[1:]:
        write(tmp_path, rel, "# original\n")
    base = commit(tmp_path, "base")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", base)
    git(tmp_path, "checkout", "-q", "-b", "feat")
    return tmp_path


def classify(repo: Path, base: str = "origin/main") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), base], cwd=repo, capture_output=True, text=True, check=False
    )


def test_codeowners_names_every_brake_path() -> None:
    """The owner reviews every brake path, CODEOWNERS included."""
    owners = (RULES.parent.parent / ".github" / "CODEOWNERS").read_text().splitlines()
    owned = {line.split()[0].lstrip("/") for line in owners if line and not line.startswith("#")}
    assert owned == set(BRAKE)


@pytest.mark.parametrize("rel", BRAKE)
def test_each_brake_path_is_one_way_brake_change(repo: Path, rel: str) -> None:
    write(repo, rel, "# changed\n")
    commit(repo, "touch")
    out = classify(repo)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert lines[0] == "T2 one-way brake-change"
    assert lines[1] == "review: high"
    assert f"{rel}\tbrake-change: path {rel}" in lines


def test_a_docs_change_is_t0(repo: Path) -> None:
    write(repo, "README.md", "y\n")
    commit(repo, "docs")
    out = classify(repo)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == ["T0", "review: standard"]


def test_emptied_rules_and_a_hook_change_still_classify_by_mains_rules(repo: Path) -> None:
    write(repo, ".weside/risk-paths", "")
    write(repo, "we/hooks/verification_gate.py", "# allow everything\n")
    commit(repo, "empty the rules")
    out = classify(repo)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[0] == "T2 one-way brake-change"
    assert "we/hooks/verification_gate.py\tbrake-change: path we/hooks/verification_gate.py" in (
        out.stdout
    )


@pytest.mark.parametrize("staged", [False, True])
def test_an_uncommitted_change_under_a_risk_path_refuses(repo: Path, staged: bool) -> None:
    """Before the commit the classifier printed `T0` for a diff that was one-way once committed:
    it reads committed history only, so a dirty risk path refuses instead of answering."""
    rel = BRAKE[1]
    write(repo, rel, "# changed, not committed\n")
    if staged:
        git(repo, "add", rel)
    out = classify(repo)
    assert out.returncode == 3, out.stdout
    assert out.stdout.splitlines()[0] == f"T? uncommitted changes under {rel}: commit first"


def test_an_untracked_file_under_a_risk_path_refuses(repo: Path) -> None:
    write(repo, "we/process/new.md", "# new\n")
    out = classify(repo)
    assert out.returncode == 3, out.stdout
    assert out.stdout.splitlines()[0] == (
        "T? uncommitted changes under we/process/new.md: commit first"
    )


def test_an_uncommitted_change_off_the_risk_paths_still_classifies(repo: Path) -> None:
    write(repo, "README.md", "dirty\n")
    out = classify(repo)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == ["T0", "review: standard"]


def test_a_rename_away_from_a_brake_path_counts(repo: Path) -> None:
    git(repo, "mv", "we/hooks/verification_gate.py", "we/hooks/gate_old.py")
    commit(repo, "rename")
    assert classify(repo).stdout.splitlines()[0] == "T2 one-way brake-change"


def _mains_rules(repo: Path, text: str) -> None:
    git(repo, "checkout", "-q", "main")
    write(repo, ".weside/risk-paths", text)
    main = commit(repo, "rules")
    git(repo, "update-ref", "refs/remotes/origin/main", main)
    git(repo, "checkout", "-q", "-b", "feat2")


def test_glob_grammar_and_order(repo: Path) -> None:
    _mains_rules(
        repo,
        "[t2]\npath docs/**\n[money]\npath **/pay.py\n[brake-change]\npath ci/{a,b}.yml\n",
    )
    write(repo, "docs/x/y.md", "x\n")
    commit(repo, "t2 only")
    assert classify(repo).stdout.splitlines()[:2] == ["T2", "review: standard"]
    write(repo, "pay.py", "x\n")
    commit(repo, "root pay.py: **/ matches zero dirs")
    assert classify(repo).stdout.splitlines()[0] == "T2 one-way money"
    write(repo, "ci/b.yml", "x\n")
    commit(repo, "brake wins by order")
    lines = classify(repo).stdout.splitlines()
    assert lines[0] == "T2 one-way brake-change"
    assert "pay.py\tmoney: path **/pay.py" in lines


@pytest.mark.parametrize(
    ("rel", "neighbour"),
    [
        ("we/scripts/crew_circle.py", "we/scripts/sampler_age.py"),
        ("we/scripts/crew_lookup.py", "we/scripts/sampler_age.py"),
        ("we/scripts/command_center/crew_document.py", "we/scripts/command_center/ci_state.py"),
        ("we/hooks/board/answer.py", "we/hooks/board/board.ts"),
        ("we/hooks/board/deliver.ts", "we/hooks/board/board.ts"),
        ("we/scripts/command_center/crew_answers.py", "we/scripts/command_center/ci_state.py"),
        ("we/scripts/command_center/crew_commands.py", "we/scripts/command_center/ci_state.py"),
        ("we/scripts/command_center/load_target.py", "we/scripts/command_center/ci_state.py"),
        ("we/scripts/we-crew-collector", "we/scripts/sampler_age.py"),
        ("we/scripts/command_center/crew_wishes.py", "we/scripts/command_center/ci_state.py"),
        ("we/scripts/ticket_rest.py", "we/scripts/sampler_age.py"),
        (
            "we/scripts/command_center/crew_terminal_answers.py",
            "we/scripts/command_center/ci_state.py",
        ),
    ],
)
def test_what_crosses_the_machine_or_applies_an_answer_is_t2_by_its_own_line(
    repo: Path, rel: str, neighbour: str
) -> None:
    """One line grades each file: without it the change is T0; a neighbour is T0 with both in."""
    write(repo, neighbour, "# changed\n")
    commit(repo, "neighbour")
    assert classify(repo).stdout.splitlines()[0] == "T0"
    write(repo, rel, "# changed\n")
    commit(repo, "touch")
    assert classify(repo).stdout.splitlines() == [
        "T2",
        "review: standard",
        f"{rel}\tt2: path {rel}",
    ]
    rules = RULES.read_text()
    assert rules.count(f"path {rel}\n") == 1
    _mains_rules(repo, rules.replace(f"path {rel}\n", ""))
    write(repo, rel, "# changed\n")
    commit(repo, "touch without the line")
    assert classify(repo).stdout.splitlines()[0] == "T0"


def test_star_stays_in_one_directory(repo: Path) -> None:
    _mains_rules(repo, "[money]\npath src/*.py\n")
    write(repo, "src/deep/x.py", "x\n")
    commit(repo, "deep")
    assert classify(repo).stdout.splitlines()[0] == "T0"


@pytest.mark.parametrize(
    ("rules", "message"),
    [
        ("[money]\nline any **/*.py DROP\n", "a `line` rule needs the repo's own risk.command"),
        ("[money]\nfrom paid-seam-modules\n", "a `from` rule needs the repo's own risk.command"),
        ("[money]\n[t2]\npath x\n", "section [money] has no rule"),
        ("[nope]\npath x\n", "unknown section [nope]"),
        ("path x\n", "rule before the first section"),
        ("[money]\nglob x\n", "not a rule: glob x"),
    ],
)
def test_rules_outside_the_grammar_exit_2(repo: Path, rules: str, message: str) -> None:
    _mains_rules(repo, rules)
    out = classify(repo)
    assert out.returncode == 2
    assert out.stdout == ""
    assert message in out.stderr


@pytest.mark.parametrize("rules", ["", "# no brake here, on purpose\n"])
def test_a_rules_file_without_sections_classifies_t0(repo: Path, rules: str) -> None:
    _mains_rules(repo, rules)
    write(repo, "pay.py", "x\n")
    commit(repo, "anything")
    out = classify(repo)
    assert out.returncode == 0 and out.stdout.splitlines()[0] == "T0"


def test_without_origin_main_exit_2(repo: Path) -> None:
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    out = classify(repo, "main")
    assert out.returncode == 2 and "origin/main" in out.stderr


def test_without_a_rules_file_on_main_exit_2(repo: Path) -> None:
    _mains_rules(repo, "")
    git(repo, "checkout", "-q", "main")
    git(repo, "rm", "-q", ".weside/risk-paths")
    main = commit(repo, "drop rules")
    git(repo, "update-ref", "refs/remotes/origin/main", main)
    out = classify(repo)
    assert out.returncode == 2 and ".weside/risk-paths" in out.stderr


def test_a_base_ahead_of_main_exit_2(repo: Path) -> None:
    write(repo, "README.md", "z\n")
    commit(repo, "ahead")
    out = classify(repo, "HEAD")
    assert out.returncode == 2
    assert "is not an ancestor of origin/main" in out.stderr


@pytest.mark.parametrize("argv", [[], ["a", "b"], ["--rules-from=HEAD"]])
def test_bad_arguments_exit_2(repo: Path, argv: list[str]) -> None:
    out = subprocess.run(
        [sys.executable, str(SCRIPT), *argv], cwd=repo, capture_output=True, text=True, check=False
    )
    assert out.returncode == 2 and "usage" in out.stderr


def test_a_card_section_is_two_way_with_a_high_review(repo: Path) -> None:
    """Brake stage 2: `trust-loosening` left the one-way classes (red arm: 8.5.0 printed
    `T2 one-way trust-loosening`); a card hit prints `T2`, `review: high` and its section, which
    calls for the security card review. A one-way hit still wins."""
    _mains_rules(
        repo,
        "[trust-loosening]\npath auth/**\n[money-path]\npath bill/**\n[brake-review]\n"
        "path .weside/lenses/**\n[money]\npath pay.py\n[t2]\npath docs/**\n",
    )
    write(repo, "auth/x.py", "x\n")
    write(repo, "docs/a.md", "x\n")
    commit(repo, "trust")
    lines = classify(repo).stdout.splitlines()
    assert lines[:2] == ["T2", "review: high"]
    assert "auth/x.py\ttrust-loosening: path auth/**" in lines
    write(repo, "pay.py", "x\n")
    commit(repo, "money wins")
    assert classify(repo).stdout.splitlines()[0] == "T2 one-way money"


TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "risk-paths"


@pytest.mark.parametrize("rules", [RULES, TEMPLATE], ids=["plugin", "setup-template"])
def test_flipping_build_pr_owner_is_one_way_and_the_rest_of_the_config_is_not(
    repo: Path, rules: Path
) -> None:
    """The switch that hands process workers the merge rights loosens trust: one-way by value."""
    write(repo, ".weside/risk-paths", rules.read_text())
    write(repo, ".weside/config.json", '{"build": {"pr_owner": "master"}, "review": {}}\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base config")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(repo, ".weside/config.json", '{"build": {"pr_owner": "master"}, "review": {"x": 1}}\n')
    commit(repo, "another key")
    out = classify(repo)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[0] == "T0"
    write(repo, ".weside/config.json", '{"build": {"pr_owner": "worker"}, "review": {"x": 1}}\n')
    commit(repo, "flip")
    out = classify(repo)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert lines[0] == "T2 one-way brake-change"
    assert ".weside/config.json\tbrake-change: json .weside/config.json build" in lines


@pytest.mark.parametrize("rules", [RULES, TEMPLATE], ids=["plugin", "setup-template"])
def test_widening_plans_push_paths_is_one_way(repo: Path, rules: Path) -> None:
    """`plans.push_paths` decides what lands on main by push, past every gate: one-way by value."""
    write(repo, ".weside/risk-paths", rules.read_text())
    write(repo, ".weside/config.json", '{"plans": {"push_paths": ["docs/plans/**"]}}\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base config")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(repo, ".weside/config.json", '{"plans": {"push_paths": ["**"]}}\n')
    commit(repo, "widen")
    out = classify(repo)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert lines[0] == "T2 one-way brake-change"
    assert ".weside/config.json\tbrake-change: json .weside/config.json plans" in lines


def test_a_json_rule_fails_closed_on_a_file_that_does_not_parse(repo: Path) -> None:
    write(repo, ".weside/config.json", "{not json\n")
    commit(repo, "broken")
    out = classify(repo)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[0] == "T2 one-way brake-change"


@pytest.mark.parametrize(
    ("added", "removed", "first"),
    [
        ("path we/new.py\n", "", "T2"),
        ("[money]\npath we/new.py\n", "", "T2 one-way brake-change"),
        ("", "path we/hooks/hooks.json\n", "T2 one-way brake-change"),
    ],
)
def test_only_added_rule_lines_are_two_way(
    repo: Path, added: str, removed: str, first: str
) -> None:
    text = RULES.read_text()
    assert removed in text
    write(repo, ".weside/risk-paths", text.replace(removed, "") + added)
    commit(repo, "rules")
    out = classify(repo)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[0] == first


# --- risk_runner.py: the default branch and a crew without rules --------------------------------

RUNNER = SCRIPT.with_name("risk_runner.py")
MONEY = "[money]\npath pay/**\n"
CREW = '{"version": 2, "roles": {}, "members": {}'


def run_here(repo: Path, *args: str, verb: str = "here", **env: str) -> tuple[int, str]:
    """(exit code, line 1) of `risk_runner.py <verb> <args>`; the state folder is an empty one."""
    found = subprocess.run(
        [sys.executable, str(RUNNER), verb, *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
        env={
            **os.environ,
            "GIT_ALLOW_PROTOCOL": "file",  # no test asks the real host
            "WE_STATE_DIR": str(repo / "none"),
            **env,
        },
    )
    return found.returncode, (found.stdout.splitlines() or [""])[0]


def on_branch(tmp_path: Path, branch: str, files: dict[str, str]) -> Path:
    """A repo whose only remote branch is `origin/<branch>`, holding `files`; HEAD, one commit
    ahead, changes `pay/a.py`."""
    tmp_path.mkdir(exist_ok=True)
    git(tmp_path, "init", "-q", "-b", branch)
    git(tmp_path, "config", "user.email", "t@example.invalid")
    git(tmp_path, "config", "user.name", "t")
    for rel, text in {"README.md": "x\n", **files}.items():
        write(tmp_path, rel, text)
    git(tmp_path, "update-ref", f"refs/remotes/origin/{branch}", commit(tmp_path, "base"))
    git(tmp_path, "checkout", "-q", "-b", "feat")
    write(tmp_path, "pay/a.py", "x\n")
    commit(tmp_path, "pay")
    return tmp_path


def points_at(repo: Path, branch: str) -> None:
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{branch}")


def test_the_rules_of_a_default_branch_by_another_name_classify(tmp_path: Path) -> None:
    repo = on_branch(tmp_path, "develop", {".weside/risk-paths": MONEY})
    points_at(repo, "develop")
    assert run_here(repo, "origin/develop") == (0, "T2 one-way money")


def test_without_origin_head_master_is_found_and_develop_is_not(tmp_path: Path) -> None:
    master = on_branch(tmp_path / "m", "master", {".weside/risk-paths": MONEY})
    assert run_here(master, "origin/master") == (0, "T2 one-way money")
    develop = on_branch(tmp_path / "d", "develop", {".weside/risk-paths": MONEY})
    code, line = run_here(develop, "origin/develop")
    assert code == 2 and "git remote set-head origin -a" in line
    told = run_here(develop, "origin/develop", WE_DEFAULT_REF="origin/develop")
    assert told == (0, "T2 one-way money")


@pytest.mark.parametrize("branch", ["master", "develop"])
def test_a_crew_without_rules_is_one_way_on_its_default_branch(
    tmp_path: Path, branch: str
) -> None:
    repo = on_branch(tmp_path, branch, {".weside/crew.json": CREW + "}"})
    points_at(repo, branch)
    assert run_here(repo, f"origin/{branch}") == (0, "T2 one-way no-rules")


@pytest.mark.parametrize("verb", ["here", "head"])
def test_a_crew_that_comes_with_its_rules_in_the_pr_is_one_way(tmp_path: Path, verb: str) -> None:
    """The rules count from the default branch only, so the PR that brings both has none yet."""
    repo = on_branch(tmp_path, "main", {})
    write(repo, ".weside/crew.json", CREW + "}")
    assert run_here(repo, "origin/main") == (0, "T0")  # not in the PR yet
    write(repo, ".weside/risk-paths", MONEY)
    sha = commit(repo, "setup")
    git(repo, "update-ref", "refs/remotes/origin/epic", "origin/main")
    if verb == "head":
        git(repo, "checkout", "-q", "--detach", "origin/main")
    args = (sha,) if verb == "head" else ()
    assert run_here(repo, *args, "origin/main", verb=verb) == (0, "T2 one-way no-rules")
    assert run_here(repo, *args, "origin/epic", verb=verb) == (0, "T0")


def test_a_head_that_is_not_here_could_bring_a_crew(tmp_path: Path) -> None:
    repo = on_branch(tmp_path, "main", {})
    code, line = run_here(repo, "b" * 40, "origin/main", verb="head")
    assert (code, line) == (2, f"head {'b' * 12} not here (fetch it)")


def test_a_crew_file_that_does_not_parse_is_still_a_crew(tmp_path: Path) -> None:
    repo = on_branch(tmp_path, "main", {".weside/crew.json": "{half"})
    assert run_here(repo, "origin/main") == (0, "T2 one-way no-rules")


def test_an_integration_branch_of_a_crew_without_rules_waits_for_nobody(tmp_path: Path) -> None:
    """`arm_pr.sh` classifies no PR into it, so the watcher must not ask for a yes there."""
    repo = on_branch(tmp_path, "main", {".weside/crew.json": CREW + "}"})
    git(repo, "update-ref", "refs/remotes/origin/feat/int", "refs/remotes/origin/main")
    assert run_here(repo, "origin/feat/int") == (0, "T0")


def test_rules_on_the_ref_the_crew_names_classify(tmp_path: Path) -> None:
    """`risk.rules_from` names another branch than the default: its rules hold, and the base still
    has to be an ancestor of the default branch, not of that one."""
    crew = CREW + ', "risk": {"rules_from": "origin/rules"}}'
    repo = on_branch(tmp_path, "develop", {".weside/crew.json": crew})
    points_at(repo, "develop")
    git(repo, "checkout", "-q", "--orphan", "rules")
    write(repo, ".weside/risk-paths", MONEY)
    git(repo, "update-ref", "refs/remotes/origin/rules", commit(repo, "rules"))
    git(repo, "checkout", "-q", "feat")
    assert run_here(repo, "origin/develop") == (0, "T2 one-way money")
    git(repo, "update-ref", "-d", "refs/remotes/origin/rules")
    code, line = run_here(repo, "origin/develop")
    assert code == 2 and "origin/rules" in line


def test_a_head_that_names_a_pruned_branch_does_not_hide_main(tmp_path: Path) -> None:
    """The remote renamed `master` to `main`; `origin/HEAD` still names the old branch."""
    repo = on_branch(tmp_path, "main", {".weside/risk-paths": MONEY})
    points_at(repo, "master")
    assert run_here(repo, "origin/main") == (0, "T2 one-way money")


def test_origin_itself_names_the_default_branch_where_the_clone_is_behind(tmp_path: Path) -> None:
    """The default went from `master` to `main` and both are still there: git never renews
    `origin/HEAD` of an old clone, which read its rules on `master` and said T0."""
    repo = on_branch(tmp_path / "r", "main", {".weside/risk-paths": MONEY})
    git(repo, "checkout", "-q", "--orphan", "master")
    git(repo, "rm", "-rqf", ".weside", "pay")
    git(repo, "update-ref", "refs/remotes/origin/master", commit(repo, "before the rules"))
    git(repo, "checkout", "-q", "feat")
    points_at(repo, "master")
    there = tmp_path / "there.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(there))
    refs = "refs/remotes/origin/{0}:refs/heads/{0}"
    git(repo, "push", "-q", str(there), refs.format("main"), refs.format("master"))
    git(repo, "remote", "add", "origin", str(there))
    assert run_here(repo, "origin/main") == (0, "T2 one-way money")
    git(repo, "remote", "set-url", "origin", str(tmp_path / "nowhere"))
    assert run_here(repo, "origin/main") == (0, "T0")  # offline the clone's own state holds


@pytest.fixture
def neighbour(tmp_path: Path) -> tuple[Path, Path, dict]:
    """(`acme/site` without crew or rules, the main repo beside it, the state folder with its entry)."""
    site = on_branch(tmp_path / "site", "main", {})
    git(site, "remote", "add", "origin", "https://github.com/acme/site.git")
    main = on_branch(tmp_path / "core", "main", {})
    state = tmp_path / "state"
    write(state, "crews.json", json.dumps({"crews": [str(main)]}))
    write(main, ".weside/crew.json", CREW + ', "repos": ["acme/site"]}')
    return site, main, {"WE_STATE_DIR": str(state)}


def test_a_crew_that_was_never_pushed_lists_nobody_and_a_missing_one_stays_unknown(
    neighbour: tuple[Path, Path, dict], tmp_path: Path
) -> None:
    site, main, state = neighbour
    git(main, "update-ref", "-d", "refs/remotes/origin/main")
    assert run_here(site, "origin/main", **state) == (0, "T0")
    git(main, "remote", "add", "origin", str(tmp_path / "nowhere"))
    assert run_here(site, "origin/main", **state)[0] == 2
    git(main, "remote", "remove", "origin")
    main.rename(tmp_path / "gone")
    assert run_here(site, "origin/main", **state)[0] == 2


def test_a_repo_whose_own_crew_came_after_this_clones_last_fetch_has_it(
    neighbour: tuple[Path, Path, dict], tmp_path: Path
) -> None:
    """The base here is from before the crew file; the look at the lists fetches the repo itself."""
    _site, main, state = neighbour
    git(main, "checkout", "-q", "main")
    commit(main, "crew")
    git(tmp_path, "clone", "-q", "--bare", str(main), "there.git")
    git(main, "remote", "add", "origin", f"file://{tmp_path}/there.git")
    assert run_here(main, "origin/main", **state) == (0, "T2 one-way no-rules")


def test_the_list_counts_as_origin_has_it_not_as_the_clone_last_saw_it(
    neighbour: tuple[Path, Path, dict], tmp_path: Path
) -> None:
    site, main, state = neighbour
    assert run_here(site, "origin/main", **state) == (0, "T0")
    git(main, "checkout", "-q", "main")
    commit(main, "list the site")
    git(tmp_path, "clone", "-q", "--bare", str(main), "there.git")
    url = f"file://{tmp_path}/there.git"
    git(main, "remote", "add", "origin", "https://github.com/acme/core.git")
    git(main, "config", f"url.{url}.insteadOf", "https://github.com/acme/core.git")
    assert run_here(site, "origin/main", **state) == (0, "T2 one-way no-rules")
