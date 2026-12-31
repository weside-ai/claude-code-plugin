#!/usr/bin/env python3
"""The one runner of a repo's risk classifier on a commit range, for the T2 panel's carry
(`lens_verdict.py`, the delta between two heads).

**The default branch** (`default_branch`, the one resolver of the plugin's gate scripts): what
`origin/HEAD` names, else `main`, else `master` where origin has it, else unknown. `default_ref` puts
GitHub's own answer first, which `arm_pr.sh` hands over in `WE_DEFAULT_REF`, then origin's, where the
runner fetches anyway (`ask_origin`): git never renews `origin/HEAD` of an old clone. The runner never takes
`<base>` for it, since the watcher passes any PR's base. The crew file is read there, and its
`risk.rules_from` then says where the rules are.

`rules(root, git)` picks the classifier, both refs fetched first: the crew's `risk.command` blob
(from `risk.rules_from`), else the plugin's `risk_paths.py` (the repo's own blob of
`we/scripts/risk_paths.py` when it carries one) over `.weside/risk-paths`, else no rules (class T0),
unless the repo belongs to a crew (`crew_present`): then the missing rules are a reason, never T0.
`run(root, git, found, head, base, timeout)` writes the classifier to a temp file and runs it
with `base` in a no-checkout worktree of `head`; line 1 must match `CLASS_LINE`. The worktree and
the temp dir go whatever happens. `risk_paths.py` gets the two refs in `WE_RISK_RULES_REF` and
`WE_DEFAULT_REF`: an older copy of it in a repo ignores a variable and would break on an argument.

`risk_runner.py here <base>` runs the same classifier in the current checkout (its uncommitted
check included), for `arm_pr.sh`: stdout is the classifier's output and exit 0 when line 1 matches
`CLASS_LINE`; otherwise one line `<classifier> exit <rc>: <why>` or `<classifier> line 1: <line>`
(or the runner's reason) and exit 2. A base without any rules prints `T2 one-way no-rules` when the
base is the default branch of a repo that belongs to a crew, so that nothing its owner never sorted
merges unseen, and `T0` in a repo without a crew and on an integration branch. A PR whose head brings
the crew file belongs to that crew already; its rules still count from the default branch only. Where
the crew cannot be told the reason is the answer (exit 2). The refs are fetched best-effort: offline,
the ref at hand decides.

`risk_runner.py head <sha> <base>` classifies the commit `sha` instead of the checkout: the same
classifier on `base` in a no-checkout worktree of `sha` (`exec_in_tree`), with the output and exit
codes of `here`. A crew's base without rules is answered before the commit is looked at; otherwise a
commit missing from this clone is a reason (`head <sha> not here (fetch it)`), exit 2. `arm_pr.sh`
runs it when its checkout is not the PR head, so the class never depends on where the arm runs.

`git(root, *args, timeout=...)` is the caller's git: stdout, or None on any failure. Python 3.9, stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional

CLASS_LINE = re.compile(r"^T[02]( one-way (\S+))?$")
DEFAULT_ENV, RULES_ENV = "WE_DEFAULT_REF", "WE_RISK_RULES_REF"
CREW_FILE, RULES_FILE = ".weside/crew.json", ".weside/risk-paths"
NO_RULES = "T2 one-way no-rules\nreview: high"
NO_DEFAULT = (
    "cannot tell the default branch of origin (no origin/HEAD, origin/main or origin/master here): "
    "run `git remote set-head origin -a`"
)
RISK_PATHS = Path(__file__).resolve().with_name("risk_paths.py")
CLASSIFY_TIMEOUT = 60

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import crew_lookup  # noqa: E402

Git = Callable[..., Optional[str]]
Found = tuple  # (argv prefix with a {file} slot, blob spec or None, rules ref)


def plain_git(root: str, *args: str, timeout: float = 20, env: dict | None = None) -> str | None:
    """stdout of `git <args>` in `root`, or None on any failure (no repo hooks)."""
    try:
        out = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            cwd=root,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None


# how git reaches a remote, whichever repo it is
REACH_ENV = (
    "GIT_ALLOW_PROTOCOL",
    "GIT_ASKPASS",
    "GIT_SSH",
    "GIT_SSH_COMMAND",
    "GIT_TERMINAL_PROMPT",
)


class CrewUnknownError(Exception):
    """Whether the repo belongs to a crew cannot be told; the message says why. Never "no crew"."""


def default_branch(root: Any, git: Git, remote: str = "origin") -> str | None:
    """The default branch of `remote` as this clone knows it (module docstring), None when unknown.
    A HEAD whose branch is gone here (renamed on the remote, then pruned) counts only when neither
    `main` nor `master` is here."""
    head = (git(root, "symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD") or "").strip()
    named = head[len(remote) + 1 :] if head.startswith(f"{remote}/") else ""
    for name in filter(None, (named, "main", "master")):
        if git(root, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{name}") is not None:
            return name
    return named or None


_ASKED: dict[str, str] = {}  # root -> the default branch origin last named (`ask_origin`)


def ask_origin(root: str, git: Git) -> str | None:
    """The default branch as origin itself names it now, None without an answer. `default_ref` uses it
    from here on; without an answer it falls back to what the clone knows."""
    told = git(root, "ls-remote", "--symref", "origin", "HEAD", timeout=20) or ""
    found = re.match(r"ref: refs/heads/(\S+)\tHEAD$", told, re.MULTILINE)
    if found is None:
        _ASKED.pop(root, None)
        return None
    _ASKED[root] = found.group(1)
    return found.group(1)


def _told() -> str | None:
    """GitHub's answer where the caller has it."""
    told = os.environ.get(DEFAULT_ENV, "").strip()
    return told if told.startswith("origin/") else None


def default_ref(root: str, git: Git) -> str | None:
    """`origin/<default branch>`: GitHub's answer, else origin's (`ask_origin`), else `default_branch`."""
    told = _told()
    if told:
        return told
    branch = _ASKED.get(root) or default_branch(root, git)
    return f"origin/{branch}" if branch else None


def on_ref(root: str, git: Git, ref: str, path: str) -> bool | None:
    """Whether `ref` holds the file `path`; None when git cannot say."""
    listed = git(root, "ls-tree", "--full-tree", "--name-only", ref, "--", path)
    return None if listed is None else bool(listed.strip())


def _merged_crew(file: Path, fetch: bool = False) -> dict:
    """A main repo's crew file as origin's default branch holds it, a reader for `crew_lookup`. One
    that is only in the working tree, or in a repo without an origin, is no crew yet. `fetch`: ask
    origin first; without an answer the clone's own state holds. Raises `LookupUnreadError`."""
    root = str(file.parent.parent)
    # the caller's GIT_DIR names its own repo, never the main one
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in REACH_ENV}
    env.setdefault("GIT_TERMINAL_PROMPT", "0")  # nobody asked for this repo: no password question

    def git(at: str, *args: str, timeout: float = 20) -> str | None:
        return plain_git(at, *args, timeout=timeout, env=env)

    branch = (ask_origin(root, git) if fetch else None) or default_branch(root, git)
    if branch and fetch:
        fetch_rules(root, f"origin/{branch}", git)
    there = on_ref(root, git, f"origin/{branch}", CREW_FILE) if branch else None
    if there is False or (not branch and file.is_file() and crew_lookup.origin(root) is None):
        raise crew_lookup.NoCrewError(f"{file}: not on origin's default branch")
    try:
        data = (
            json.loads(git(root, "show", f"origin/{branch}:{CREW_FILE}") or "") if there else None
        )
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise crew_lookup.LookupUnreadError(f"{file}: not read on origin's default branch")
    return data


def listed_crew(root: str | Path, fetch: bool = False) -> tuple[crew_lookup.Answer, dict]:
    """(the crew whose main repo lists the repo at `root`, that crew file's content; {} without one),
    by the rule of `crew_lookup` over the main repos' default branches: a file in a working tree never
    counts, the PR it brakes could edit it. `fetch`: with the lists as origin has them now."""
    held: dict[Path, dict] = {}

    def read(file: Path) -> dict:
        held[file] = _merged_crew(file, fetch)
        return held[file]

    answer = crew_lookup.in_lists(root, read)
    return answer, held.get(answer.path, {}) if answer.path else {}


def crew_present(
    root: str, git: Git, ref: str, fetch: bool = False, head: str | None = None
) -> bool:
    """Whether the repo belongs to a crew: `ref` holds a crew file of its own, parsing or not, a main
    repo lists the repo (`listed_crew`), or the PR's `head` brings the crew file (setup's first PR).
    Raises `CrewUnknownError`."""
    own = on_ref(root, git, ref, CREW_FILE)
    if own is None:
        raise CrewUnknownError(f"cannot read {ref} (fetch it)")
    if own:
        return True
    answer, _crew = listed_crew(root, fetch)
    if answer.kind == crew_lookup.UNKNOWN:
        raise CrewUnknownError(
            f"cannot tell whether this repo belongs to a crew: {answer.why}; clone or fetch that main "
            f"repo there again, or take its entry out of {crew_lookup.DIRECTORY} in the state folder"
        )
    if answer.kind == crew_lookup.FOUND:  # its own too: a crew file newer than `ref`
        return True
    brings = on_ref(root, git, head, CREW_FILE) if head else False
    if brings is None:
        raise CrewUnknownError(f"head {head[:12]} not here (fetch it)")
    return brings


def crew_on(root: str, git: Git, ref: str) -> dict:
    """`ref`'s `.weside/crew.json` as a dict; {} when it has none or it does not parse."""
    raw = git(root, "show", f"{ref}:{CREW_FILE}")
    try:
        doc = json.loads(raw or "")
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _risk(crew_doc: dict, default: str) -> tuple[str, str | None]:
    """(`risk.rules_from`, else the default branch; `risk.command`, else None) of a crew file."""
    risk = crew_doc.get("risk")
    risk = risk if isinstance(risk, dict) else {}
    ref, command = risk.get("rules_from"), risk.get("command")
    return (
        ref if isinstance(ref, str) and ref.strip() else default,
        command if isinstance(command, str) and command.strip() else None,
    )


def rules_ref(crew_doc: dict, default: str) -> str:
    """The ref a crew file (as written, without `crew.py`'s defaults) keeps its rules on."""
    return _risk(crew_doc, default)[0]


def crew_ref(root: Any, crew: dict) -> str:
    """The ref a loaded crew reads its plans and rules on: `risk.rules_from`, else the default branch,
    `origin/main` where that is unknown."""
    named = (crew.get("risk") or {}).get("rules_from")
    return str(named or default_ref(str(root), plain_git) or "origin/main")


def fetch_rules(root: str, ref: str, git: Git) -> bool:
    """Fetch `origin/<branch>` so the rules are current; False when it cannot be fetched (a ref
    outside `origin/` is not fetched and must exist)."""
    remote, _, branch = ref.partition("/")
    if remote == "origin" and branch:
        refspec = f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
        if git(root, "fetch", "-q", "--no-tags", "origin", refspec, timeout=60) is None:
            return False
    return git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is not None


def _default_fetched(root: str, git: Git) -> str | None:
    """`default_ref`; a clone that holds none of the names (a single-branch one) asks origin for
    `main`, then `master`."""
    if not _told():
        ask_origin(root, git)
    named = default_ref(root, git)
    if named is not None:
        return named
    return next((r for r in ("origin/main", "origin/master") if fetch_rules(root, r, git)), None)


def rules(  # noqa: PLR0911
    root: str, git: Git, fetch: bool = True, head: str | None = None
) -> Found | None | str:
    """(argv prefix with a {file} slot, blob spec to write there or None, rules ref);
    None when the repo uses no rules (class T0); a str is the reason it cannot be computed.
    `fetch=False`: the caller fetched; the default branch only has to exist here. `head`: the PR's
    head, whose crew file counts as the repo's (`crew_present`)."""
    default = _default_fetched(root, git) if fetch else default_ref(root, git)
    if default is None:
        return NO_DEFAULT
    if fetch and not fetch_rules(root, default, git):
        return f"`git fetch origin {default.split('/', 1)[1]}` failed; the rules must be current"
    if not fetch and git(root, "rev-parse", "--verify", "-q", f"{default}^{{commit}}") is None:
        return f"no {default} here (fetch it)"
    rules_from, command = _risk(crew_on(root, git, default), default)
    if fetch and rules_from != default and not fetch_rules(root, rules_from, git):
        return f"{rules_from} could not be fetched"
    if command:
        parts = command.split()
        return ["{file}", *parts[1:]], f"{rules_from}:{parts[0]}", rules_from
    there = on_ref(root, git, rules_from, RULES_FILE)
    if there is None:
        return f"no {rules_from} here (fetch it)"
    if not there:
        try:
            present = crew_present(root, git, default, fetch, head)
        except CrewUnknownError as exc:
            return str(exc)
        if not present:
            return None
        return (
            f"this repo's crew has no risk rules on {rules_from}; until `{RULES_FILE}` (`/we:setup` "
            "brings a starter) or a `risk.command` is there, every PR into the default branch is "
            "one-way and waits for the human's yes"
        )
    own = f"{rules_from}:we/scripts/risk_paths.py"
    blob = own if git(root, "cat-file", "-e", own) is not None else None
    return [sys.executable, "{file}"], blob, rules_from


def _refs_env(root: str, git: Git, rules_from: str) -> dict[str, str]:
    """The two refs `risk_paths.py` reads: the rules' and the default branch's."""
    return {RULES_ENV: rules_from, DEFAULT_ENV: default_ref(root, git) or rules_from}


def exec_in_tree(
    root: str,
    git: Git,
    blob: str | None,
    args: list[str],
    tree_ref: str,
    timeout: float,
    refs: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess | None, str | None]:
    """(the finished run, None) or (None, why): the script `blob` (a `<ref>:<path>` spec, or None
    for the plugin's `risk_paths.py`) written to a temp file and run as `<file> <args>` in a
    no-checkout worktree of `tree_ref`. Every argv entry `{file}` is the script; `refs` joins its
    environment. The temp dir goes
    and `git worktree prune` drops the scratch tree's entry, always (never `remove --force`)."""
    tmp = tempfile.mkdtemp(prefix="we-merge-class.")
    tree = os.path.join(tmp, "head")
    try:
        script, why = _write_script(root, git, blob, tmp)
        if script is None:
            return None, why
        added = git(
            root, "worktree", "add", "--no-checkout", "--detach", tree, tree_ref, timeout=60
        )
        if added is None:
            return None, f"`git worktree add` of {tree_ref[:9]} failed"
        return _exec(script, args, tree, timeout, refs)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        git(root, "worktree", "prune")


def _write_script(
    root: str, git: Git, blob: str | None, tmp: str
) -> tuple[str | None, str | None]:
    """(path, None) of the classifier written into `tmp`, or (None, why)."""
    script = os.path.join(tmp, "classifier")
    if blob is None:
        shutil.copyfile(RISK_PATHS, script)
    else:
        body = git(root, "show", blob)
        if body is None:
            return None, f"`{blob}` is missing"
        Path(script).write_text(body, encoding="utf-8")
    os.chmod(script, 0o700)
    return script, None


def _exec(
    script: str, args: list[str], cwd: str, timeout: float, refs: dict[str, str] | None = None
) -> tuple[subprocess.CompletedProcess | None, str | None]:
    """The classifier run as `<args>` with every `{file}` its path, in `cwd`."""
    argv = [script if a == "{file}" else a for a in args]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | (refs or {})
    try:
        out = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return None, f"the classifier ran past {timeout:.0f} s"
    except OSError as exc:
        return None, f"the classifier is not runnable: {exc.strerror}"
    return out, None


def run(
    root: str,
    git: Git,
    found: Found,
    head: str,
    base: str,
    timeout: float = CLASSIFY_TIMEOUT,
) -> tuple[list[str] | None, str | None]:
    """(output lines with the class as line 1, None) or (None, why): the classifier on `base` in
    a no-checkout worktree of `head` (`exec_in_tree`)."""
    prefix, blob, rules_from = found
    refs = _refs_env(root, git, rules_from)
    out, why = exec_in_tree(root, git, blob, [*prefix, base], head, timeout, refs)
    if out is None:
        return None, why
    lines = out.stdout.splitlines() or [""]
    line = lines[0].strip()
    if out.returncode != 0 or not CLASS_LINE.match(line):
        last = (out.stderr.strip().splitlines() or [line or "no output"])[-1]
        return None, f"the classifier exited {out.returncode}: {last}"
    return [line, *lines[1:]], None


def classifier_name(found: Found) -> str:
    """`risk_paths.py` for the plugin's classifier, else the crew command's script path."""
    _prefix, blob, _rules_from = found
    if blob is None or blob.endswith(":we/scripts/risk_paths.py"):
        return "risk_paths.py"
    return blob.split(":", 1)[1]


def _has_rules(root: str, git: Git, ref: str) -> bool | None:
    """`ref` carries `.weside/risk-paths` or a crew `risk.command`; None when git cannot say."""
    if _risk(crew_on(root, git, ref), ref)[1]:
        return True
    return on_ref(root, git, ref, RULES_FILE)


def _another_branch(root: str, git: Git, base: str, default: str) -> bool:
    """`base` names a branch of origin that is not the default one. A commit or a local branch
    counts as the default branch: the stricter answer."""
    full = (git(root, "rev-parse", "--symbolic-full-name", base) or "").strip()
    return full.startswith("refs/remotes/origin/") and full != f"refs/remotes/{default}"


def _without_rules(  # noqa: PLR0911
    root: str, base: str, git: Git, sha: str
) -> tuple[int, str] | None:
    """The answer for a `base` without rules (module docstring); None when the crew keeps its rules
    on another ref, which then classify. `sha`: the PR's head."""
    default = default_ref(root, git)
    if default is not None and _another_branch(root, git, base, default):
        return 0, "T0"
    try:
        if not crew_present(root, git, base, fetch=True, head=sha):
            return 0, "T0"
    except CrewUnknownError as exc:
        return 2, str(exc)
    if default is None:
        return 2, NO_DEFAULT
    rules_from, _command = _risk(crew_on(root, git, base), default)
    if rules_from != default:
        fetch_rules(root, rules_from, git)
        there = _has_rules(root, git, rules_from)
        if there is None:
            return 2, f"no {rules_from} here (fetch it)"
        if there:
            return None
    return 0, NO_RULES


def _classifier(  # noqa: PLR0911
    root: str, base: str, git: Git, sha: str | None = None
) -> tuple[Found | None, tuple[int, str] | None]:
    """(the classifier `rules` found, None) or (None, the answer without one) for `here` and
    `head`: `(0, <class>)` when there are no rules to run, `(2, why)` when it cannot be told.
    `sha`, when given, must be a commit in this clone."""
    if git(root, "rev-parse", "--verify", "-q", f"{base}^{{commit}}") is None:
        return None, (2, f"no {base} here (fetch it)")  # an absent base cannot say it has no rules
    if not _told():
        ask_origin(root, git)
    there = _has_rules(root, git, base)
    if there is None:
        return None, (2, f"cannot read {base} (fetch it)")
    if not there:
        answer = _without_rules(root, base, git, sha or "HEAD")
        if answer is not None:
            return None, answer
    if sha is not None and git(root, "cat-file", "-e", f"{sha}^{{commit}}") is None:
        return None, (2, f"head {sha[:12]} not here (fetch it)")
    default = default_ref(root, git)
    if default is not None:
        fetch_rules(root, default, git)
        rules_from, _command = _risk(crew_on(root, git, default), default)
        if rules_from != default:
            fetch_rules(root, rules_from, git)
    found = rules(root, git, fetch=False, head=sha or "HEAD")
    if found is None:
        return None, (0, "T0")
    if isinstance(found, str):
        return None, (2, found)
    return found, None


def here(
    root: str, base: str, git: Git = plain_git, timeout: float = CLASSIFY_TIMEOUT
) -> tuple[int, str]:
    """(0, the classifier's stdout) or (2, one line why): the crew's classifier on `base` in the
    checkout `root` itself, so a risk path with uncommitted changes is seen (`arm_pr.sh`)."""
    found, answer = _classifier(root, base, git)
    if found is None:
        return answer
    prefix, blob, rules_from = found
    name = classifier_name(found)
    tmp = tempfile.mkdtemp(prefix="we-arm-class.")
    try:
        script, why = _write_script(root, git, blob, tmp)
        out = None
        if script is not None:
            out, why = _exec(
                script, [*prefix, base], root, timeout, _refs_env(root, git, rules_from)
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if out is None:
        return 2, f"{name}: {why}"
    return _judge(name, out)


def head(
    root: str, sha: str, base: str, git: Git = plain_git, timeout: float = CLASSIFY_TIMEOUT
) -> tuple[int, str]:
    """(0, the classifier's stdout) or (2, one line why): the crew's classifier on `base` in a
    no-checkout worktree of the commit `sha`, whatever this checkout holds (`arm_pr.sh`)."""
    found, answer = _classifier(root, base, git, sha)
    if found is None:
        return answer
    prefix, blob, rules_from = found
    name = classifier_name(found)
    refs = _refs_env(root, git, rules_from)
    out, why = exec_in_tree(root, git, blob, [*prefix, base], sha, timeout, refs)
    if out is None:
        return 2, f"{name}: {why}"
    return _judge(name, out)


def _judge(name: str, out: subprocess.CompletedProcess) -> tuple[int, str]:
    """(0, stdout) for a class on line 1 and exit 0; (2, one line why) otherwise."""
    line = (out.stdout.splitlines() or [""])[0].strip()
    if out.returncode != 0:
        last = line or (out.stderr.strip().splitlines() or ["no output"])[-1]
        return 2, f"{name} exit {out.returncode}: {last}"
    if not CLASS_LINE.match(line):
        return 2, f"{name} line 1: {line or 'empty'}"
    return 0, out.stdout.rstrip("\n")


def main(argv: list[str]) -> int:
    ok = (len(argv) == 2 and argv[0] == "here") or (len(argv) == 3 and argv[0] == "head")
    if not ok or any(a.startswith("-") for a in argv[1:]):
        print("usage: risk_runner.py here <base> | head <sha> <base>", file=sys.stderr)
        return 2
    root = plain_git(os.getcwd(), "rev-parse", "--show-toplevel")
    if root is None:
        print("not a git checkout")
        return 2
    if argv[0] == "head":
        code, text = head(root.strip(), argv[1], argv[2])
    else:
        code, text = here(root.strip(), argv[1])
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
