#!/usr/bin/env python3
"""Carry a receipts job's verdict onto the board (docs/board.md § Acceptance).

Usage:
  accept.py [--board FILE] run --run-id ID [--hold KEY=REASON]...
  accept.py [--board FILE] queue
  accept.py [--board FILE] walked KEY --comment-file FILE

The verdict contract (`accept.json`, version 1; fixture `fixtures/accept/accept_verdict.json`):
`{version, rc, run_id, run_url, stories: [{key, verdict, oracles: {receipt: [n], ci: [n],
walk: [n]}, ci_tests: {n: test}, checks: [{id, ac, persona, status, observed}], walk: [{ac,
persona, screen}], suite: {passes, line}, not_proven, owner, reason}]}`. `verdict` is `done`,
`walk`, `red` or `hold`; `suite` is `main_green.py verdict --json` of the RC commit, required for `done`.
The repo's job writes it into the artifact `staging-receipts-<rc>` of its RC run; this script
only carries it.

run      takes a run id, never a file. Before anything is downloaded it reads, through one `gh`
         seam (`gh api repos/{owner}/{repo}/actions/runs/<id>`, `git ls-remote --tags origin`):
         (1) the run's `path` is `.weside/config.json` `acceptance.receipts_workflow` and that
         file exists on origin's default branch; (2) its `event` is `push` and its `head_branch` matches
         `acceptance.rc_tag_glob`; (3) its `head_sha` is the tag's peeled commit, an ancestor of
         that branch. A failure exits 1 with `refused: run <id> <reason>`. An artifact listed
         `expired` or not listed exits 1 with `verdict expired, rerun receipts on the RC`. After
         the download (4) the verdict must name exactly that `rc` and `run_id`.
         Before anything moves, each `done` entry's PRs are read (`missing_prs`): a PR of this repo
         on the key's last `in_review` row whose merge commit the candidate lacks makes the entry a
         `hold` with the reason `PR #<n> not in <rc>`, since a commit with the key can lie in the
         candidate without the story's own PR; the next candidate closes it.
         Then per entry: a key whose last transitions row is `done` prints `skip: <KEY> already
         done`; `done` runs `board.move_done` (the board re-checks the entry) and then queues
         its `walk` items as one line with `after_done: true` (also on a rerun of the RC whose
         Done row lacks that line); `walk` appends one line to board-accept.jsonl (one open
         line per key across RCs); `red` appends its
         finding and prints `route: <member> <KEY> <check> FAIL — <reason>` (the entry's
         `owner` when it is a crew member, else `roles.coordinator`); `hold` prints `hold: <KEY>
         <reason>`. A (key, rc) already logged is skipped, so a rerun writes nothing twice. One
         `carry:` line holds every op, last. A refused entry prints its lines and the run goes
         on; the exit is then 1. An unreadable verdict exits 2. `--hold KEY=REASON` (repeatable)
         carries KEY's entry as a `hold` with that reason whatever its verdict, unless KEY is
         Done already; a KEY the verdict lacks exits 1 before anything moves: the caller's hold for an open operator step (skills/accept § 1); a later
         run of the same RC without it moves the story to Done.
queue    the open walks: `<KEY> AC<n> <persona> · <screen> (rc <rc>)` per open walk line, else
         `queue: empty`. A walk of an RC whose version prod already has (newest `v*` tag without
         `-rc` on origin) is not listed; no readable tag lists all. A walk line is open until a later `walked` line of its key; one without
         `after_done` also closes when the key's last transitions row is `done`.
walked   closes KEY's open walk queued after Done (`after_done`): the comment file needs a
         `Not proven:` line; appends `{rc, key,
         outcome: walked, ts}`, prints `walked: <KEY> (rc <rc>)` and the comment as `carry:`.
         No open walk, a walk verdict's walk or no `Not proven:` line exits 1 and writes nothing.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import board  # noqa: E402
import crew as crew_mod  # noqa: E402
import risk_runner  # noqa: E402
import ticket_adapter  # noqa: E402

VERSION = 1
VERDICTS = ("done", "walk", "red", "hold")
EXPIRED = "verdict expired, rerun receipts on the RC"
GH_TIMEOUT = 60


class AcceptError(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


class Gh:
    """The one seam to GitHub and the remote: every read `run` makes before it trusts a verdict."""

    def __init__(self, cwd=None):
        self.cwd = cwd

    def _out(self, argv, what):
        try:
            done = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=GH_TIMEOUT,
                check=False,
                cwd=self.cwd,
            )
        except FileNotFoundError:
            raise AcceptError(f"{what}: {argv[0]} not found", 2) from None
        except subprocess.TimeoutExpired:
            raise AcceptError(f"{what}: {argv[0]} ran past {GH_TIMEOUT} s", 2) from None
        return done

    def _api(self, path, what):
        done = self._out(["gh", "api", path], what)
        if done.returncode != 0:
            why = (done.stderr.strip().splitlines() or [f"exit {done.returncode}"])[-1]
            raise AcceptError(f"{what}: gh api failed: {why}", 2)
        try:
            return json.loads(done.stdout)
        except ValueError:
            raise AcceptError(f"{what}: gh printed no JSON", 2) from None

    def run(self, run_id):
        return self._api(f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}", f"run {run_id}")

    def artifacts(self, run_id):
        data = self._api(
            f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}/artifacts?per_page=100",
            f"run {run_id} artifacts",
        )
        return data.get("artifacts") or [] if isinstance(data, dict) else []

    def released_version(self):
        """The newest prod tag `v*` (no `-rc`) on origin; None when no tag can be read."""
        try:
            tags = self._out(["git", "ls-remote", "--tags", "origin"], "tags").stdout
        except AcceptError:
            return None
        return max(map(_version, PROD_TAG.findall(tags)), default=None)

    def main_ref(self):
        """`origin/<default branch>` (`risk_runner.default_ref`)."""
        ref = risk_runner.default_ref(str(self.cwd or "."), risk_runner.plain_git)
        if ref is None:
            raise AcceptError(risk_runner.NO_DEFAULT, 2)
        return ref

    def on_main(self, path):
        ref = self.main_ref()
        self._out(["git", "fetch", "-q", "origin", ref.partition("/")[2]], "git fetch")
        return self._out(["git", "cat-file", "-e", f"{ref}:{path}"], "git").returncode == 0

    def tag_commit(self, tag):
        """The tag's peeled commit on origin, or None."""
        # Both patterns: without the `^{}` one an annotated tag yields only its tag object.
        argv = [
            "git",
            "ls-remote",
            "--tags",
            "origin",
            f"refs/tags/{tag}",
            f"refs/tags/{tag}^{{}}",
        ]
        done = self._out(argv, "git ls-remote")
        plain = peeled = None
        for line in done.stdout.splitlines():
            sha, _, ref = line.partition("\t")
            if ref == f"refs/tags/{tag}^{{}}":
                peeled = sha
            elif ref == f"refs/tags/{tag}":
                plain = sha
        return peeled or plain

    def merge_commit(self, repo, number):
        """The PR's merge commit, or None while it is not merged (GitHub's `merge_commit_sha` is
        then a test merge)."""
        pr = self._api(f"repos/{repo}/pulls/{number}", f"PR {repo}#{number}")
        return pr.get("merge_commit_sha") if pr.get("merged") else None

    def is_ancestor(self, sha, of):
        # A commit this clone lacks is no ancestor either: `of` is local with all its history.
        argv = ["git", "merge-base", "--is-ancestor", sha, of]
        return self._out(argv, "git merge-base").returncode == 0

    def download(self, run_id, name, dest):
        argv = ["gh", "run", "download", str(run_id), "-n", name, "-D", str(dest)]
        done = self._out(argv, f"run {run_id} download")
        if done.returncode != 0:
            why = (done.stderr.strip().splitlines() or [f"exit {done.returncode}"])[-1]
            raise AcceptError(f"run {run_id}: artifact {name} not downloaded: {why}", 2)
        return Path(dest) / "accept.json"


def acceptance_config(root):
    path = Path(root) / ".weside" / "config.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        config = {}
    except (OSError, ValueError) as exc:
        raise AcceptError(f"{path}: unreadable ({exc})", 2) from None
    section = (config.get("acceptance") if isinstance(config, dict) else None) or {}
    missing = [k for k in ("receipts_workflow", "rc_tag_glob") if not section.get(k)]
    if missing:
        raise AcceptError(
            f"{path}: acceptance.{' and acceptance.'.join(missing)} not set "
            "(the workflow whose RC run uploads the verdict, the RC tag glob)",
            2,
        )
    return section["receipts_workflow"], section["rc_tag_glob"]


def provenance(gh, run_id, workflow, tag_glob):
    """The run's (tag, commit, `<owner>/<repo>`) after conditions (1) to (3), else AcceptError
    `refused: run <id> <reason>`."""

    def refuse(reason):
        return AcceptError(f"refused: run {run_id} {reason}")

    run = gh.run(run_id)
    path = str(run.get("path") or "")
    if path.split("@", 1)[0] != workflow or not gh.on_main(workflow):
        raise refuse(f"not the receipts workflow: {path or 'none'}")
    event, tag = run.get("event"), str(run.get("head_branch") or "")
    if event != "push" or not fnmatch.fnmatchcase(tag, tag_glob):
        raise refuse(f"not a push of an RC tag: {event} {tag or 'none'}")
    sha = str(run.get("head_sha") or "")
    if not sha or gh.tag_commit(tag) != sha:
        raise refuse(f"head_sha {sha or 'none'} is not the commit of {tag}")
    main = gh.main_ref()
    if not gh.is_ancestor(sha, main):
        raise refuse(f"head_sha {sha} of {tag} is not on {main}")
    repo = (run.get("repository") or {}).get("full_name")
    if not repo:
        raise refuse("names no repository")
    return tag, sha, repo


def fetch_verdict(gh, run_id, tag):
    name = f"staging-receipts-{tag}"
    listed = [a for a in gh.artifacts(run_id) if isinstance(a, dict) and a.get("name") == name]
    if not listed or any(a.get("expired") for a in listed):
        raise AcceptError(f"refused: run {run_id} {EXPIRED}")
    with tempfile.TemporaryDirectory(prefix="we-accept-") as tmp:
        path = gh.download(run_id, name, tmp)
        try:
            verdict = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AcceptError(f"run {run_id}: {name}/accept.json unreadable ({exc})", 2) from None
    if not isinstance(verdict, dict) or verdict.get("version") != VERSION:
        raise AcceptError(f"run {run_id}: accept.json is no version {VERSION} verdict", 2)
    if not isinstance(verdict.get("stories"), list):
        raise AcceptError(f"run {run_id}: accept.json has no stories list", 2)
    if verdict.get("rc") != tag or str(verdict.get("run_id")) != str(run_id):
        raise AcceptError(
            f"refused: run {run_id} verdict names {verdict.get('rc')}/{verdict.get('run_id')}, "
            f"run is {tag}/{run_id}"
        )
    return verdict


PROD_TAG = re.compile(r"refs/tags/v(\d+(?:\.\d+)*)$", re.M)
RC_TAG = re.compile(r"v(\d+(?:\.\d+)*)-rc")


def _version(text):
    return tuple(int(part) for part in text.split("."))


class Log:
    """<stem>-accept.jsonl beside the board (`board-accept.jsonl` for board.json): one line per (key, rc) outcome that is not a move."""

    def __init__(self, state):
        self.state = state
        self.path = state.log_path("accept")

    def lines(self):
        return board._read_jsonl(self.path)

    def append(self, line):
        return board._append_jsonl(self.path, line)

    def logged(self, key, rc):
        return any(x.get("key") == key and x.get("rc") == rc for x in self.lines())

    def open_walks(self, released=None):
        """`{key: first open walk line}`, without the walks of an RC up to `released`
        (`Gh.released_version`); the log keeps them. A walk closes by a later `walked` line of its key; a
        walk queued without `after_done` (a `walk` verdict) also closes when the key is Done."""
        last = self.state.last_rows()
        out = {}
        for x in self.lines():
            key = x.get("key")
            if not isinstance(key, str):
                continue
            if x.get("outcome") == "walked":
                out.pop(key, None)
                continue
            if x.get("outcome") != "walk":
                continue
            rc = RC_TAG.match(str(x.get("rc")))
            if released and rc and _version(rc[1]) <= released:
                continue
            if not x.get("after_done") and (last.get(key) or {}).get("to") == "done":
                continue
            out.setdefault(key, x)
        return out


def missing_prs(state, gh, verdict, sha, repo, skip=()):
    """`{key: reason}` for each `done` entry whose own PR the candidate `sha` lacks: the PRs of
    `repo` on the key's last `in_review` row. A key without such a row, Done already or in `skip`
    is not read."""
    reviewed = {}
    for row in state.transitions():
        if row.get("to") == "in_review" and isinstance(row.get("key"), str):
            reviewed[row["key"]] = row.get("pr") or []
    last, out = state.last_rows(), {}
    for entry in verdict["stories"]:
        if not isinstance(entry, dict) or entry.get("verdict") != "done":
            continue
        key = entry.get("key")
        if not isinstance(key, str) or key in skip or (last.get(key) or {}).get("to") == "done":
            continue
        missing = []
        for url in reviewed.get(key) or []:
            found = board._PR_URL.match(str(url))
            if not found or f"{found[1]}/{found[2]}".lower() != repo.lower():
                continue
            commit = gh.merge_commit(repo, int(found[3]))
            if not commit or not gh.is_ancestor(commit, sha):
                missing.append(f"PR #{found[3]}")
        if missing:
            out[key] = f"{', '.join(missing)} not in {verdict.get('rc')}"
    return out


def _route_to(crew, owner):
    if isinstance(owner, str) and owner.strip():
        found = crew_mod.member(crew, owner)
        if found:
            return found[0]
    return (crew.get("roles") or {}).get("coordinator") or "roles.coordinator"


def _finding(entry):
    for c in entry.get("checks") or []:
        if not isinstance(c, dict):
            continue
        observed = str(c.get("observed") or "")
        if c.get("status") == "FAIL" or observed.startswith("NOT TESTABLE"):
            return f"{c.get('id') or 'AC' + str(c.get('ac'))} FAIL — {observed}".rstrip(" —")
    return f"FAIL — {entry.get('reason') or 'no failing check named'}"


def _walk_line(entry):
    items = [w for w in entry.get("walk") or [] if isinstance(w, dict)]
    uniq = lambda vals: list(dict.fromkeys(str(v) for v in vals if v))  # noqa: E731
    return {
        "acs": [f"AC{w.get('ac')}" for w in items],
        "persona": ", ".join(uniq(w.get("persona") for w in items)) or None,
        "screen": "; ".join(uniq(w.get("screen") for w in items)) or None,
    }


def _queue_line(x):
    return f"{x['key']} {', '.join(x.get('acs') or [])} {x.get('persona')} · {x.get('screen')} (rc {x.get('rc')})"


def _queue_after_done(log, entry, rc, ts, released):
    """The walk of a `done` entry, queued once per (key, rc) and only while none is open."""
    key = entry["key"]
    queued = any(
        x.get("key") == key and x.get("rc") == rc and x.get("after_done") for x in log.lines()
    )
    if not _walk_line(entry)["acs"] or queued or key in log.open_walks(released):
        return
    line = log.append(
        {
            "rc": rc,
            "key": key,
            "outcome": "walk",
            "after_done": True,
            **_walk_line(entry),
            "ts": ts,
        }
    )
    print("walk: " + _queue_line(line))


def _carry_done(state, crew, adapter, verdict, entry, now, released):
    """An entry whose key is Done already (`skip`), or a `done` entry: the move, then its walk.
    Returns the move's ops, or None when the board refused it."""
    key, rc, ts = entry["key"], verdict.get("rc"), board._iso(now)
    done = entry.get("verdict") == "done"
    last = state.last_rows().get(key) or {}
    if last.get("to") == "done":
        print(f"skip: {key} already done")
        if done and last.get("rc") == rc:  # a rerun of the RC that set Done still queues its walk
            _queue_after_done(Log(state), entry, rc, ts, released)
        return []
    try:
        row, moved, sample = board.move_done(
            state, key, crew, now, adapter, entry=entry, rc=rc, run_url=verdict.get("run_url")
        )
    except board.BoardError as exc:
        print(str(exc), file=sys.stderr)
        return None
    print(json.dumps(row, ensure_ascii=False))
    if sample:
        print(sample)
    _queue_after_done(Log(state), entry, rc, ts, released)
    return moved


def carry_verdict(state, crew, adapter, verdict, now, holds=None, released=None):
    """One pass over the entries; returns (ops, refused). `holds` ({key: reason}) turns an entry
    into a `hold` before its verdict is read."""
    holds = holds or {}
    log, rc = Log(state), verdict.get("rc")
    ops, refused = [], False
    ts = board._iso(now)
    for item in verdict["stories"]:
        entry = item
        key = entry.get("key") if isinstance(entry, dict) else None
        if not isinstance(key, str):
            print("refused: an entry without a key", file=sys.stderr)
            refused = True
            continue
        if key in holds and (state.last_rows().get(key) or {}).get("to") != "done":
            entry = {**entry, "verdict": "hold", "reason": holds[key]}
        kind = entry.get("verdict")
        if kind == "done" or (state.last_rows().get(key) or {}).get("to") == "done":
            moved = _carry_done(state, crew, adapter, verdict, entry, now, released)
            if moved is None:
                refused = True
            else:
                ops += moved
            continue
        if kind not in VERDICTS:
            print(
                f"refused: {key} verdict {kind!r} is none of {', '.join(VERDICTS)}",
                file=sys.stderr,
            )
            refused = True
            continue
        if log.logged(key, rc):
            print(f"skip: {key} {kind} already recorded for {rc}")
            continue
        if kind == "walk":
            queued = log.open_walks(released).get(key)
            if queued:
                print(f"skip: {key} walk already queued (rc {queued.get('rc')})")
                continue
            line = log.append(
                {"rc": rc, "key": key, "outcome": "walk", **_walk_line(entry), "ts": ts}
            )
            print("walk: " + _queue_line(line))
        elif kind == "red":
            owner = _route_to(crew, entry.get("owner"))
            finding = _finding(entry)
            log.append(
                {
                    "rc": rc,
                    "key": key,
                    "outcome": "red",
                    "finding": finding,
                    "owner": owner,
                    "ts": ts,
                }
            )
            print(f"route: {owner} {key} {finding}")
        else:
            reason = entry.get("reason") or "no reason given"
            log.append({"rc": rc, "key": key, "outcome": "hold", "reason": reason, "ts": ts})
            print(f"hold: {key} {reason}")
    return ops, refused


def _toplevel():
    done = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise AcceptError("accept.py: not inside a git checkout (no toplevel)", 2)
    return Path(done.stdout.strip())


def holds_of(values):
    """`--hold KEY=REASON` values as {key: reason}; a value without a key or a reason refuses."""
    holds = {}
    for value in values or []:
        key, _, reason = value.partition("=")
        if not key.strip() or not reason.strip():
            raise AcceptError(f"accept.py run: --hold {value!r} is not KEY=REASON", 2)
        holds[key.strip()] = reason.strip()
    return holds


def cmd_run(state, args, now, adapter, gh):
    holds = holds_of(args.hold)
    workflow, glob = acceptance_config(_toplevel())
    crew = board.load_crew()
    if adapter is None:
        try:
            adapter = ticket_adapter.adapter_for(crew)
        except ValueError as exc:
            raise AcceptError(f"crew: {exc}", 2) from None
    gh = gh or Gh()
    tag, sha, repo = provenance(gh, args.run_id, workflow, glob)
    verdict = fetch_verdict(gh, args.run_id, tag)
    keys = {e.get("key") for e in verdict["stories"] if isinstance(e, dict)}
    unknown = sorted(k for k in holds if k not in keys)
    if unknown:  # a mistyped hold would let the story it meant go Done
        raise AcceptError(
            "\n".join(f"refused: --hold {k} names no entry of this RC" for k in unknown), 1
        )
    holds.update(missing_prs(state, gh, verdict, sha, repo, skip=holds))
    ops, refused = carry_verdict(state, crew, adapter, verdict, now, holds, gh.released_version())
    board._print_carry(ops)
    return 1 if refused else 0


def cmd_queue(state, args, now, adapter, gh):
    walks = Log(state).open_walks((gh or Gh()).released_version())
    print("\n".join(_queue_line(x) for x in walks.values()) if walks else "queue: empty")
    return 0


def cmd_walked(state, args, now, adapter, gh):
    """Close the key's open walk with the walker's comment (a `Not proven:` line)."""
    head = f"accept.py walked {args.key}: refused:"
    log = Log(state)
    released = (gh or Gh()).released_version()
    walk = log.open_walks(released).get(args.key) or log.open_walks().get(args.key)
    if walk is None:
        raise AcceptError(f"{head} no open walk (accept.py queue)")
    if not walk.get("after_done"):
        raise AcceptError(
            f"{head} a walk verdict (rc {walk.get('rc')}) holds no Done: it stays queued until a "
            "later RC's done entry moves the story"
        )
    try:
        text = Path(args.comment_file).read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise AcceptError(f"{head} --comment-file {args.comment_file}: {exc.strerror}") from None
    if not board.NOT_PROVEN.search(text):
        raise AcceptError(
            f"{head} --comment-file {args.comment_file} has no line `Not proven: <what>`"
        )
    if adapter is None:
        try:
            adapter = ticket_adapter.adapter_for(board.load_crew())
        except ValueError as exc:
            raise AcceptError(f"crew: {exc}", 2) from None
    log.append({"rc": walk.get("rc"), "key": args.key, "outcome": "walked", "ts": board._iso(now)})
    print(f"walked: {args.key} (rc {walk.get('rc')})")
    board._print_carry(adapter.comment(args.key, text))
    return 0


def parser():
    p = argparse.ArgumentParser(prog="accept.py", description="Carry a receipts job's verdict.")
    p.add_argument(
        "--board", help="the board file (default: the crew's board.file, else board.py's default)"
    )
    verbs = p.add_subparsers(dest="verb", required=True)
    r = verbs.add_parser("run", help="carry the verdict of one RC run")
    r.add_argument("--run-id", dest="run_id", required=True)
    r.add_argument("--hold", action="append", default=[], metavar="KEY=REASON")
    r.set_defaults(run=cmd_run)
    q = verbs.add_parser("queue", help="the open walks")
    q.set_defaults(run=cmd_queue)
    w = verbs.add_parser("walked", help="close a key's open walk with its comment")
    w.add_argument("key")
    w.add_argument("--comment-file", dest="comment_file", required=True)
    w.set_defaults(run=cmd_walked)
    return p


def main(argv=None, now=None, adapter=None, gh=None):
    """`adapter` and `gh` are the tests' fakes; None means the crew's transport and `Gh()`."""
    args = parser().parse_args(argv)
    try:
        if args.verb in (
            "run",
            "walked",
        ):  # a write: the same crew guard as every board.py write (AC11)
            refusal, _stamp = board.crew_guard(argparse.Namespace(verb="accept", board=args.board))
            if refusal:
                raise board.BoardError(refusal, code=3)
        state = board.StateDir(args.board or board.default_board())
        return args.run(state, args, now or board._now(), adapter, gh)
    except (AcceptError, board.BoardError) as exc:
        print(str(exc), file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
