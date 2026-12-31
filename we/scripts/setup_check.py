#!/usr/bin/env python3
"""What `/we:setup` tells about the repo it stands in: its default branch, the GitHub settings a crew
needs, and at the end what this repo lacks. It only reads and prints JSON; the skill words it.

Usage (in the repo):
  setup_check.py repo      before the first question
      {"default_branch": "main"|null, "stop": {"reason", "command"}|null,
       "github": [{"id", ...}], "merge_method": "merge"|"squash"|"rebase"|null}
  setup_check.py missing   after the files are written
      {"missing": [{"part", "without", "role"?, "holder"?}], "unread"?: [{"file", "reason"}]}

`repo`: the default branch is GitHub's answer, else origin's, else this clone's (`risk_runner.py`, the
one resolver). A repo without an origin is on its own branch until it gets one; `stop` is set only
where an origin exists and nobody can say. `github` holds a line only for what is off or unread:
`auto_merge_off`, `no_required_check`, `merge_commits_off` (each with `link`, the last with the
`method` left), `no_checks` (no workflow and no required check, the case `arm_pr.sh` names too) and
`unread` (`setting`, `reason`). GitHub leaves a field out for an account that may not see it: that is
`unread`, never "on". `merge_method` is null when it was not read.

`missing`: only what is absent. A crew's keys count only for a crew file in this repo: a repo another
crew lists is set up there. Exit 0 in every case, 2 on usage. Python 3.9, stdlib only.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import crew as crewlib  # noqa: E402
import crew_lookup  # noqa: E402
import risk_runner  # noqa: E402

TIMEOUT = 30
HIDDEN = "GitHub does not show it to this account"
METHODS = ("merge", "squash", "rebase")
FIELD = {
    "merge": "allow_merge_commit",
    "squash": "allow_squash_merge",
    "rebase": "allow_rebase_merge",
}
# crew key, the role that needs it, what does not work without it
CREW_KEYS = (
    ("files.goals", "product", "the Ready gate checks no story against a goal"),
    ("release.runbook", "acceptance", "a release has no written steps to follow"),
    ("oracles.receipt_check", "acceptance", "a story plan with a receipt check is refused"),
    (
        "acceptance.mock_persona",
        "acceptance",
        "a story plan with a receipt check through your server is refused",
    ),
    ("flow.main_state_command", "machinery", "nobody sees whether the default branch is green"),
    ("launch.restore", "coordinator", "the sessions are not brought back after a crash"),
)
TICKETS_KEY = (
    "flow.tickets_jql",
    "coordinator",
    "the standup does not see a ticket moved in Jira by hand",
)
WORKER_KEY = (
    "launch.worker",
    "master",
    "workers run inside the master's session, not on their own",
)


def _git(root: str, *args: str, timeout: float = 20) -> str | None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return risk_runner.plain_git(root, *args, timeout=timeout, env=env)


def _run(argv: list[str]) -> tuple[str | None, str]:
    """(stdout, "") or (None, why)."""
    try:
        env = {**os.environ, "GH_PROMPT_DISABLED": "1"}
        done = subprocess.run(
            argv, capture_output=True, text=True, timeout=TIMEOUT, check=False, env=env
        )
    except subprocess.TimeoutExpired:
        return None, "GitHub did not answer in time"
    except OSError as exc:
        return None, f"{argv[0]}: {type(exc).__name__}"
    if done.returncode == 0:
        return done.stdout, ""
    said = [line.strip() for line in (done.stderr or done.stdout).splitlines() if line.strip()]
    return None, said[0] if said else f"exit {done.returncode}"


def _unread(setting: str, reason: str) -> dict[str, str]:
    return {"id": "unread", "setting": setting, "reason": reason}


def _repo(slug: str) -> tuple[dict[str, Any], str]:
    """(the repo as GitHub shows it, "") or ({}, why)."""
    if not shutil.which("gh"):
        return {}, "gh is not installed"
    out, why = _run(["gh", "api", f"repos/{slug}"])
    if out is None:
        return {}, why
    try:
        found = json.loads(out)
    except ValueError:
        found = None
    return (found, "") if isinstance(found, dict) else ({}, "GitHub's answer is not readable")


def _slug(root: str) -> tuple[str | None, str]:
    """(`owner/repo` on GitHub, "") or (None, why the settings cannot be read)."""
    try:
        named = crew_lookup.origin(root)
    except crew_lookup.LookupUnreadError as exc:
        return None, str(exc)
    if named and named.count("/") == 1:
        return named, ""
    has_one = _git(root, "remote", "get-url", "origin") is not None
    return None, "origin is not on github.com" if has_one else "this repo has no origin"


def _no_branch(root: str) -> dict[str, str]:
    """Why nobody can name the default branch, and the command that settles it."""
    heads = _git(root, "ls-remote", "--heads", "origin")
    here = (_git(root, "symbolic-ref", "--short", "HEAD") or "").strip()
    if heads is None:
        command = "git fetch origin && git remote set-head origin -a"
        return {"reason": "origin does not answer", "command": command}
    names = [
        line.split("refs/heads/", 1)[1] for line in heads.splitlines() if "refs/heads/" in line
    ]
    if not names:
        return {
            "reason": "origin has no branch yet",
            "command": f"git push -u origin {here or '<branch>'}",
        }
    name = here if here in names else names[0] if len(names) == 1 else "<branch>"
    return {
        "reason": "origin names no default branch",
        "command": f"git fetch origin && git remote set-head origin {name}",
    }


def default_branch(root: str, github: dict[str, Any]) -> tuple[str | None, dict | None]:
    """(the default branch, None) or (None, the stop)."""
    told = github.get("default_branch")
    if isinstance(told, str) and told:
        return told, None
    if _git(root, "remote", "get-url", "origin") is None:
        own = (_git(root, "symbolic-ref", "--short", "HEAD") or "").strip()
        if own:
            return own, None
        return None, {"reason": "no branch is checked out", "command": "git switch <branch>"}
    branch = risk_runner.ask_origin(root, _git) or risk_runner.default_branch(root, _git)
    return (branch, None) if branch else (None, _no_branch(root))


def _checks(slug: str, branch: str) -> list[dict[str, str]]:
    script = str(_HERE / "required_checks.sh")
    names, why = _run(["bash", script, "--repo", slug, branch])
    path = f"repos/{slug}/contents/.github/workflows?ref={branch}"
    flows, flows_why = _run(["gh", "api", path])
    none_there = flows is None and "HTTP 404" in flows_why
    lines = []
    if names is None:
        lines.append(_unread("required checks", why.removeprefix("gh failed: ")))
    elif not names.strip():
        if none_there:
            return [{"id": "no_checks"}]
        link = f"https://github.com/{slug}/settings/branches"
        lines.append({"id": "no_required_check", "link": link})
    if flows is None and not none_there:
        lines.append(_unread("workflows", flows_why))
    return lines


def _merging(slug: str, repo: dict[str, Any]) -> tuple[list[dict[str, str]], str | None]:
    """(what is off or unread, the method the repo allows)."""
    allowed = {m: repo.get(FIELD[m]) for m in METHODS}
    if not isinstance(allowed["merge"], bool):
        return [_unread("merge commits", HIDDEN)], None
    method = next((m for m in METHODS if allowed[m] is True), None)
    if method == "merge":
        return [], method
    if method is None:
        return [_unread("merge method", HIDDEN)], None
    link = f"https://github.com/{slug}/settings"
    return [{"id": "merge_commits_off", "link": link, "method": method}], method


def check_repo(root: str) -> dict[str, Any]:
    slug, why = _slug(root)
    repo: dict[str, Any] = {}
    if slug:
        repo, why = _repo(slug)
    branch, stop = default_branch(root, repo)
    out = {"default_branch": branch, "stop": stop, "github": [], "merge_method": None}
    if not slug or not repo:
        out["github"] = [_unread("the GitHub settings", why)]
        return out
    lines = []
    if repo.get("allow_auto_merge") is False:
        link = f"https://github.com/{slug}/settings"
        lines.append({"id": "auto_merge_off", "link": link})
    elif repo.get("allow_auto_merge") is not True:
        lines.append(_unread("auto-merge", HIDDEN))
    if branch:
        lines += _checks(slug, branch)
    merging, out["merge_method"] = _merging(slug, repo)
    out["github"] = lines + merging
    return out


def _review_format(root: Path) -> bool:
    """Whether a file under `.github` makes a review end with the marker `/we:ci-review` reads."""
    for path in sorted((root / ".github").rglob("*")):
        if path.suffix not in (".yml", ".yaml", ".md") or not path.is_file():
            continue
        if "VERDICT:" in path.read_text(encoding="utf-8", errors="replace"):
            return True
    return False


def _crew_parts(crew: dict[str, Any], config: dict[str, Any]) -> list[dict[str, str]]:
    keys = list(CREW_KEYS)
    if crew["board"]["ticketing"] == "jira":
        keys.append(TICKETS_KEY)
    agents = config.get("agents")
    if not (isinstance(agents, dict) and agents.get("worker_launch") not in (None, "subagent")):
        keys.append(WORKER_KEY)
    lacking = [
        (f"roles.{role}", role, "nobody owns this role")
        for role in crewlib.ROLE_KEYS
        if role not in crew["roles"]
    ]
    for dotted, role, without in keys:
        block, name = dotted.split(".")
        if not crew[block].get(name):
            lacking.append((dotted, role, without))
    out = []
    for dotted, role, without in lacking:
        line = {"part": dotted, "without": without, "role": role}
        holder = crewlib.holder_name(crew, role) if role in crewlib.ROLE_KEYS else None
        out.append({**line, "holder": holder} if holder else line)
    return out


def check_missing(root: str) -> dict[str, Any]:
    here, lacks, unread = Path(root), [], []
    config: dict[str, Any] | None = {}
    path = here / ".weside" / "config.json"
    if path.is_file():
        try:
            config = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(config, dict):
                raise ValueError("needs an object")
        except (OSError, ValueError) as exc:
            config = None
            unread.append({"file": ".weside/config.json", "reason": str(exc)})
    crew = None
    path = here / ".weside" / "crew.json"
    if path.is_file():
        try:
            crew = crewlib.load(path, paths=False)
        except crewlib.CrewError as exc:
            unread.append({"file": ".weside/crew.json", "reason": str(exc)})
    acceptance = (config or {}).get("acceptance")
    bound = acceptance if isinstance(acceptance, dict) else {}
    if config is not None and not (bound.get("receipts_workflow") and bound.get("rc_tag_glob")):
        without = "no story is checked on a release candidate; it is Done once it is merged"
        lacks.append({"part": "receipts job", "without": without})
    if not _review_format(here):
        without = "a review's verdict and severities are not read from its comment"
        lacks.append({"part": "review comment format", "without": without})
    if not shutil.which("cswap"):
        without = "sessions do not move to another account when one is used up"
        lacks.append({"part": "account switcher", "without": without})
    if crew is not None:
        if not crew["flow"]["log_dir"]:
            without = "a worker that waits for an answer is not reported"
            lacks.append({"part": "sampler", "without": without})
        lacks += _crew_parts(crew, config or {})
    return {"missing": lacks, **({"unread": unread} if unread else {})}


def main(argv: list[str]) -> int:
    verbs = {"repo": check_repo, "missing": check_missing}
    if len(argv) != 1 or argv[0] not in verbs:
        print("usage: setup_check.py repo|missing", file=sys.stderr)
        return 2
    top = _git(".", "rev-parse", "--show-toplevel")
    print(json.dumps(verbs[argv[0]]((top or os.getcwd()).strip()), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
