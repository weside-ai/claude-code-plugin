#!/usr/bin/env python3
"""The event poller's sources: one round over GitHub, the cluster and the local checks.

A round reads only what ``events.sources`` of the project's ``.weside/config.json`` names; this
module names no repo, workflow, job, status context, tag or namespace. Each finding is an event
(``Event``) of one kind of ``KINDS``, deduplicated by its key in the poller's ``state.json``
(``seen``, 14 days). A source absent from the config is off.

Kinds and their config keys (``events.sources.<key>``):

``main_red`` (``red``: a list of ``{repo, relevant, never_red, branch, repair_branch_prefix}``)
    Per repo the newest red ``push`` or ``schedule`` run per workflow on the branch (default
    ``main``), younger than 24 h, never a workflow of ``never_red``; it counts when the workflow
    name matches ``relevant`` (a regex, default none), else when one of its red jobs is a required
    check of the branch (``required_checks.sh``, cached 1 h). An older red run of the same workflow
    is marked seen silently. The first round per repo and branch records the red runs silently.
    Each new red run's culprit is the pull request of its head commit (``commits/<sha>/pulls``, one
    call per new red run): its number and story key (``Round.key_rx`` on its head branch, else its
    title) ride in the event for the ``epic_master`` target (``epic_owner.py``); an unreadable
    culprit leaves both out (the route then says ``epic unknown``).
    With ``repair_branch_prefix`` a red run waits while a pull request from such a branch of the
    repo itself is open, or was merged after the run, up to ``REPAIR_WAIT_S`` (30 min) after its
    opening; a green run of the workflow in that time drops the finding. Without such a pull
    request yet, a run that finished less than ``REPAIR_GRACE_S`` (5 min) ago waits too.
    The RC suite's open issue by an author of ``rc.trusted_authors`` whose body carries the marker
    ``<!-- we-event {"kind":"main_red","sha":…,"run":…,"failing":[…],"epics":[…]} -->`` is a
    ``main_red`` too (``&lt;``, ``&gt;`` and ``&amp;`` in it unescaped), once per marker run id, read from the open-issue list of ``rc.repo`` (shared
    by update time, 20 a round: the RC issue stays open for long and the shared list loses it): at most ``MARKER_IDS`` failing ids matching
    ``_NODE_ID``; none readable gives ``ids unreadable``. A marker of another author is ignored.
``pr_checks_red`` / ``pr_conflict`` / ``pr_review_verdict`` / ``pr_green`` / ``pr_merged`` (``pulls``:
``{repos, review_rx, merged_window}``)
    Per repo and round one GraphQL query (``pulls_query``): the open pull requests (first 50) with
    head, base, ``mergeable`` and the head commit's rollup, the 20 last updated merged ones, and per
    PR open in the round before its contexts' ``isRequired(pullRequestNumber:)``, which
    ``arm_pr.sh`` counts beside the branch's list; a PR new this round gets no ``pr_green`` before
    the next one. A
    context's verdict is ``flow_report.context_class`` (a set conclusion wins over the status) and
    the PR's ``flow_report.pr_verdict`` over the base's required checks (``required_checks.sh``,
    cached 1 h): the rule ``arm_pr.sh`` judges by. Transitions only, each once: a required check
    concluded failure, cancelled or timed out (``pr_checks_red``, per check id; any check when the
    base requires none), ``mergeable`` CONFLICTING (``pr_conflict``, per head), a check whose name
    matches ``review_rx`` (default ``review``, case-insensitive) concluded (``pr_review_verdict``,
    pass or red, per check id; such a check is never also ``pr_checks_red``), the verdict ``pass``
    (``pr_green``, per head), merged within ``merged_window`` hours (default 2) (``pr_merged``, per
    PR). A draft gives no ``pr_checks_red`` (its CI may be red by design); what is still red once it is
    ready fires then. A red Codex check whose comment says ``VERDICT:DRAFT`` for this head judged
    nothing and gives no ``pr_review_verdict`` (``_codex_unread``, one comment read per red Codex
    check, none in a quiet round). The first round per repo records silently. Each event carries the PR's story key from its
    head branch, else its title (the title only matches, it never enters a field).
``run_queued_long`` (``queued``: ``{repo, limit_min, limits, recheck_max}``)
    A run queued longer than ``limit_min`` (default 60) or ``limits[<workflow name>]``. The queued list also returns finished runs: each candidate past
    its limit is read once by its id and counts only while that read says ``queued`` and none of
    its jobs has started (a run reads ``queued`` while one job waits for a runner and the others
    run); at most ``recheck_max`` (default 5) such reads a round, the rest wait for the next round.
    A pull request's run is ``pr_run_queued_long`` instead, with ``story`` from a head branch of
    the repo itself: to the epic's master as a digest unless a route of its own says else
    (``event_routes.py``). A fork's run shows its workflow id and branch ``?``, never its names.
``requested_by_rx`` (optional, on ``rc``, ``queued`` and ``rc_cut``)
    A regex whose group 1 reads the requester from a run's ``display_title`` (a workflow whose
    ``run-name`` ends ``· <requested_by or event>``); one plain token becomes ``by`` and the line
    ends ``· by <token>``.
``issue_new`` (``issues``: ``{repos, skip_authors, skip_labels}``)
    A new open issue (never a pull request, never one of ``skip_authors``, never one with a label
    of ``skip_labels``, never one of ``rc.repo`` that is a ``main_red`` marker's). The title of an
    author of ``rc.trusted_authors`` rides along; any other issue is its number. The first round per
    repo records the open issues silently: only what comes after is news. An issue older than the
    14-day dedupe window is never news (its seen key aged out, the issue did not).
``rc_verdict_red`` / ``rc_verdict_green`` (``rc``: ``{repo, workflow, plan_job, status_contexts,
tag_pattern, tag_refs, clone, issue_titles: {red, infra}}``)
    Per completed ``workflow_dispatch`` run of the loop workflow on a release candidate: the plan
    job's log names ``"target": "rc"``, the sha (fallback the ``REF: <sha>`` line) and the lane,
    which the line names as its suite (RC suite, night suite, another lane by name, none: suite unreadable); the verdict
    is the commit status of that run on the sha under the first of ``status_contexts`` (a list, in
    order: a renamed context runs beside the old one for a while) the sha carries (``success``
    green, ``failure`` red, ``error`` infra), else the run's conclusion (``cancelled``, ``timed_out``: infra). The tag
    comes from ``git ls-remote --tags origin <tag_refs>`` in ``clone`` (default the project root).
    The cause of a red or infra verdict is the open issue titled ``issue_titles[verdict]``, else
    the run's red job names. The first round records the completed runs silently; a run older than
    24 h is never news; an unreadable plan log is retried two rounds, then reported with tag ``?``.
``release_pr_blocked`` / ``prod_gate_blocked`` (``release_pr``: ``{repo, rc_title, prod_title,
wait_min}``)
    From the open pull request list (one call): an open bot pull request whose title matches ``rc_title`` (group 1 the tag) is blocked when it
    is older than ``wait_min`` (default 30) minutes, and once per red check (a required one; any
    red check when the branch requires none). ``prod_title`` matches a production release: the
    same findings are ``prod_gate_blocked``, damage. The title only matches; it never reaches a
    line (the tag must match ``rc.tag_pattern`` or ``prod_tag_pattern``).
``prod_gate_blocked`` (``prod_release``: ``{repo, workflow, tag_pattern, wait_min, gate_job}``)
    A production release that runs as a tag push: one call per round reads the newest 20 ``push``
    runs of the release workflow (``workflow``: its file name); a run counts when its
    ``head_branch`` (the pushed tag) matches ``tag_pattern`` in full (default ``PROD_TAG``;
    ``event_routes.validate`` refuses a pattern that takes an RC tag such as ``v1.2.3-rc.1``).
    Once per run attempt and finding: concluded ``failure``, ``cancelled``,
    ``timed_out`` or ``startup_failure`` within 24 h (a second call reads its jobs: the cause is the
    red job names, ``gate_job`` first and named the gate), and still unfinished past ``wait_min``
    (default 30) minutes after its start, whatever its age. The first round per repo and workflow
    records the completed runs silently; an unfinished one past its wait is news at once. Branch
    pushes of the same workflow share the 20 runs: the workflow should run on tags only.
``rc_cut_waiting`` (``rc_cut``: ``{repo, workflow, job, wait_min}``)
    The cut job of an in-progress run of the workflow, running longer than ``wait_min`` (30).
``rollout_stuck`` (``rollout``: ``{namespace, kubeconfig}``)
    ``kubectl get jobs,deployments`` (read only, only when the kubeconfig file exists): a Job not
    owned by a CronJob whose ``Failed`` condition turned true within 24 h, a Deployment whose
    ``Progressing`` condition has reason ``ProgressDeadlineExceeded`` (once per generation).
``rate_limit`` (``rate_limit: true`` or ``{below}``)
    Hourly the bot token's ``core.remaining`` is read; it is an event only under ``below`` (default
    1000), and once when it is back above.
``delivery_broken`` (always on; ``ledger``, the crew's ``board-deliveries.jsonl``)
    The board's answers reach nobody: the newest deliveries failed two or more times in a row
    (``broken_delivery``). Once per outage, keyed by its first failure; reads one local file.
``disk`` / ``local_check`` (``events.local_checks``: a list of commands)
    Each command runs with a 120 s timeout; each stdout line is one event: of the kind its first
    word names, lower-cased, when that word is ``disk``, else ``local_check``. The command is the
    host's own: its line is the one text not built from ids (its owner writes it).
``permission_prompt`` (``sessions``: ``{interval_s, waiting}``)
    Every ``interval_s`` (default 60) one ``claude agents --json`` (``worker_launch.sessions``,
    read only: the source never writes to a session, its socket or its CLI). A session whose
    ``waitingFor`` is one of ``waiting`` (default ``permission prompt``, ``sandbox request``,
    ``dialog open``, ``input needed``: an MCP tool's confirmation dialog) opens an episode keyed ``<sessionId>:<tool_use id>`` (``transcript.py``: the
    call it waits on; unreadable → ``<sessionId>:<waitingFor>:<first sample>``). A key seen in two
    consecutive samples is one event, once (seen 14 days): ``source_at`` the first sample, fields
    the session's name (else the first 8 characters of its id), its tmux window's name when it runs
    in one (``tmux list-panes``, read only), the tool's name and the waiting state, each a plain
    token or left out; a tool's input never. A sample without the wait closes the episode silently:
    an answered prompt, a prompt seen once (shorter than one interval) give no event.
    While the episode stays open it is one more event ``REPEAT_FIRST_S`` (30 min) after that, then
    every ``REPEAT_EVERY_S`` (2 h): same object, fields ``waited_min`` and ``starter_sid`` (the live
    session that started the waiting worker, from the launcher's state file). A repeat goes to the
    starter and the coordinator only (``event_poller.route``). A closed episode never repeats, also
    when the same call waits again.
``poll_error``
    A ``gh``, ``git`` or ``kubectl`` failure, at most one per hour (the poller routes it to
    ``machinery`` unless ``routes`` says otherwise).
``config_error``
    An invalid ``events:`` block (the poller emits it, ``event_routes.validate`` names the error).
``crew_command``
    The owner's command to chosen sessions, or a state request: the fixed line to one session whose own
    companion in weside asks for its state, which does not come from the owner. No source finds it and no route names it, the poller
    takes it from an order file (``event_poller.py`` § Orders).

An event carries only ids, numbers, names of workflows, checks, jobs and deployments, validated
tags, and URLs built from ids (``event_routes.render`` builds the line from them). A PR or issue
title (but an ``rc.trusted_authors`` issue's), a body, a log line or a condition message never enters one.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))
import crew as crew_mod
from transcript import pending_tool_use

KINDS = (
    "main_red",
    "run_queued_long",
    "pr_run_queued_long",
    "issue_new",
    "rc_verdict_red",
    "rc_verdict_green",
    "release_pr_blocked",
    "prod_gate_blocked",
    "rc_cut_waiting",
    "rollout_stuck",
    "rate_limit",
    "delivery_broken",
    "disk",
    "local_check",
    "poll_error",
    "config_error",
    "permission_prompt",
    "pr_checks_red",
    "pr_conflict",
    "pr_review_verdict",
    "pr_green",
    "pr_merged",
    "crew_command",
    "crew_message",
)
COMMAND = "crew_command"
MESSAGE = "crew_message"
# kinds an older config may still route: the route is ignored, never refused
RETIRED_KINDS = ("dispatch_superseded",)
PR_KINDS = ("pr_checks_red", "pr_conflict", "pr_review_verdict", "pr_green", "pr_merged")
DAMAGE_KINDS = ("prod_gate_blocked",)  # damage by nature; a route may mark more
RATE_BELOW = 1000
HOUR = 3600
DAY = 24 * HOUR
TRUSTED_EVENTS = frozenset({"push", "schedule", "workflow_dispatch"})
PR_EVENTS = frozenset({"pull_request", "pull_request_target"})
KEEP_S = 14 * 86400
RED = ("failure", "timed_out", "cancelled")
VERDICT = {"success": "green", "failure": "red", "error": "infra"}
GH = "https://github.com"
REQUIRED_CHECKS = Path(__file__).resolve().parent.parent / "required_checks.sh"

_SAFE_NAME = re.compile(r"[^\w .:/()+#,@-]")
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9._/+-]{1,120}$")
_K8S = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")
_REASON = re.compile(r"^[A-Za-z]{1,64}$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"  # OSC with its payload, to BEL or ST
    r"|\x1b\[[0-?]*[ -/]*[@-~]"  # CSI
    r"|\x1b[@-_]"  # two-byte escapes
)
_REPO = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
PROD_TAG = r"^v\d+\.\d+\.\d+$"
WAITING = ("permission prompt", "sandbox request", "dialog open", "input needed")
SESSIONS_INTERVAL_S = 60
REPEAT_FIRST_S = 30 * 60
REPAIR_WAIT_S = 30 * 60
REPAIR_GRACE_S = 5 * 60
REPEAT_EVERY_S = 2 * 3600
_SESSION_ID = re.compile(r"^[A-Za-z0-9-]{8,80}$")
_SESSION_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_TOOL = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_NODE_ID = re.compile(r"^[A-Za-z0-9_./:\[\]-]{1,200}$")
_KEY = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_MARKER = re.compile(r"<!--\s*we-event\s+(\{.*?\})\s*-->", re.DOTALL)
MARKER_IDS = 10
CODEX_COMMENT = "<!-- codex-review -->"
DEFAULT_KEY_RX = crew_mod.DEFAULTS["naming"]["key"]
PULLS_QUERY = """query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    open: pullRequests(states: OPEN, first: 50, orderBy: {field: UPDATED_AT, direction: DESC}) {
      nodes { number title headRefName headRefOid baseRefName mergeable isDraft
        commits(last: 1) { nodes { commit { oid statusCheckRollup { contexts(first: 100) { nodes {
          __typename
          ... on CheckRun { databaseId name status conclusion startedAt
            checkSuite { workflowRun { workflow { name } } } }
          ... on StatusContext { context state }
        } } } } } } }
    }
    merged: pullRequests(states: MERGED, first: 20, orderBy: {field: UPDATED_AT, direction: DESC}) {
      nodes { number title headRefName mergedAt mergeCommit { oid } }
    }
ALIASES  }
}"""
# `isRequired` takes the PR's number, which a list query cannot pass per node: each PR open in
# the round before gets an aliased block in the same query (`arm_pr.sh`'s READ asks the same).
PR_REQUIRED = """    pr{n}: pullRequest(number: {n}) {{ headRefOid
      commits(last: 1) {{ nodes {{ commit {{ oid statusCheckRollup {{ contexts(first: 100) {{ nodes {{
        __typename
        ... on CheckRun {{ databaseId name isRequired(pullRequestNumber: {n}) }}
        ... on StatusContext {{ context isRequired(pullRequestNumber: {n}) }}
      }} }} }} }} }} }}
    }}
"""


def pulls_query(numbers: list[int]) -> str:
    """The one query of a repo's round: the lists plus ``isRequired`` per known open PR."""
    aliases = "".join(PR_REQUIRED.format(n=int(n)) for n in sorted(set(numbers))[:50])
    return PULLS_QUERY.replace("ALIASES", aliases)


def with_required(pr: dict, alias: Any) -> bool:
    """Copy the alias's ``isRequired`` onto the PR's head contexts; False when the alias is
    missing or names another head (the flags are then unknown and no ``pr_green`` is judged)."""
    if not isinstance(alias, dict) or alias.get("headRefOid") != pr.get("headRefOid"):
        return False
    commit = (((alias.get("commits") or {}).get("nodes") or [{}])[0] or {}).get("commit") or {}
    flags = {}
    for c in ((commit.get("statusCheckRollup") or {}).get("contexts") or {}).get("nodes") or []:
        if isinstance(c, dict):
            ident = c.get("databaseId") if c.get("__typename") == "CheckRun" else c.get("context")
            flags[(c.get("__typename"), ident)] = c.get("isRequired") is True
    mine = (((pr.get("commits") or {}).get("nodes") or [{}])[0] or {}).get("commit") or {}
    for c in ((mine.get("statusCheckRollup") or {}).get("contexts") or {}).get("nodes") or []:
        if isinstance(c, dict):
            ident = c.get("databaseId") if c.get("__typename") == "CheckRun" else c.get("context")
            c["isRequired"] = flags.get((c.get("__typename"), ident), False)
    return True


def name_of(value: Any, limit: int = 100) -> str:
    """A workflow, job or check name for a line: one line, no markup, at most ``limit`` chars."""
    text = _SAFE_NAME.sub("", " ".join(str(value or "").split()))
    return text[:limit] or "?"


def token_of(value: Any) -> str:
    """A branch or login: kept when it is one plain token, else ``?``."""
    text = str(value or "")
    return text if _SAFE_TOKEN.match(text) else "?"


def session_label(name: Any, session_id: Any) -> str:
    """A session for a line: its name when it is one plain token, else its id's first 8 chars."""
    text = str(name or "")
    if _SESSION_NAME.match(text):
        return text
    sid = str(session_id or "")
    return sid[:8] if _SESSION_ID.match(sid) else "?"


def tool_label(name: Any) -> str:
    text = str(name or "")
    return text if _TOOL.match(text) else "unknown"


def window_label(name: Any) -> str | None:
    text = str(name or "")
    return text if _SESSION_NAME.match(text) else None


def list_sessions() -> list[dict]:
    """``claude agents --json`` through the one reader of the CLI (``worker_launch.sessions``)."""
    scripts = str(Path(__file__).resolve().parent.parent)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import worker_launch  # noqa: PLC0415  (only a crew with a sessions source pays the import)

    return worker_launch.sessions()


def run_url(repo: str, run_id: Any) -> str:
    return f"{GH}/{repo}/actions/runs/{int(run_id)}"


def newest(nodes: list[dict]) -> list[dict]:
    """Only the newest run of each check (workflow and name) on the head, as `watch-pr-checks.sh`'s
    CLASSIFY judges: a draft run's red check beside the ready run's is history. A run not started
    yet counts as the newest."""

    def ckey(c: dict) -> tuple:
        wf = (((c.get("checkSuite") or {}).get("workflowRun") or {}).get("workflow") or {}).get(
            "name"
        )
        return (wf or "", c.get("name") or c.get("context") or "")

    def at(c: dict) -> str:
        t = str(c.get("startedAt") or c.get("createdAt") or "")
        return "9999" if not t or t.startswith("0001-") else t

    best: dict[tuple, dict] = {}
    for c in nodes:
        k = ckey(c)
        if k not in best or at(c) >= at(best[k]):
            best[k] = c
    return [c for c in nodes if best.get(ckey(c)) is c]


def epoch(ts: Any) -> float | None:
    try:
        return (
            datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ")
            .replace(tzinfo=timezone.utc)
            .timestamp()
        )
    except ValueError:
        return None


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def broken_delivery(ledger: str | Path | None) -> dict[str, str] | None:
    """``{since, reason}`` when the newest deliveries of the board's ledger failed two or more times
    in a row, else None: the rule of ``hooks/board/deliver.ts`` ``brokenDelivery`` (per recipient
    the newest row; an owner's copy, a late answer and a resubmit say nothing about the way)."""
    try:
        lines = Path(ledger or "").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    rows: dict[tuple, tuple[str, dict]] = {}
    for line in lines:
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("delivered"), bool):
                continue
            key = (row.get("id"), row.get("answer_ts"), row.get("role"))
            ts = str(
                row.get("ts") or ""
            )  # one writer format: ISO UTC, so text order is time order
            if key not in rows or ts >= rows[key][0]:
                rows[key] = (ts, row)
    failed: list[tuple[str, dict]] = []
    for ts, row in sorted(rows.values(), key=lambda r: r[0], reverse=True):
        if row.get("role") in ("owner", "asker_late") or row.get("reason") == "resubmitted":
            continue
        if row["delivered"]:
            break
        failed.append((ts, row))
    if len(failed) < 2:
        return None
    return {"since": failed[-1][0], "reason": str(failed[0][1].get("reason") or "not delivered")}


def event_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


@dataclass
class Event:
    kind: str
    key: str  # the dedupe key, also the source of ``id``
    object: str  # what folding groups by: same kind and object within fold_s is one line
    source_at: str | None
    fields: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return event_id(self.key)

    def row(self, observed_at: str, damage: bool) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "object": self.object,
            "source_at": self.source_at,
            "observed_at": observed_at,
            "fields": self.fields,
            "damage": damage,
        }


Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class Round:
    """One round of every configured source over ``state`` (mutated in place).

    ``run`` is ``subprocess.run`` (tests keep it and put fake ``gh``, ``git`` and ``kubectl``
    scripts on ``PATH``); ``env`` is the environment the children get (``PATH``, ``HOME``)."""

    def __init__(
        self,
        sources: dict[str, Any],
        state: dict[str, Any],
        now: float,
        *,
        local_checks: list[str] | None = None,
        root: str | None = None,
        env: dict[str, str] | None = None,
        run: Runner = subprocess.run,
        due: set[str] | None = None,
        sessions: Callable[[], list[dict]] = list_sessions,
        key_rx: str | re.Pattern | None = None,
        ledger: str | Path | None = None,
    ):
        self.src = sources or {}
        self.key_rx = (
            re.compile(key_rx or DEFAULT_KEY_RX) if not isinstance(key_rx, re.Pattern) else key_rx
        )
        self.due = due  # the source groups this round runs (``main``, ``sessions``); None: all
        self.list_sessions = sessions
        self.ledger = ledger
        self.st = state
        self.now = now
        self.local_checks = list(local_checks or [])
        self.root = root or os.getcwd()
        self.env = dict(os.environ if env is None else env)
        self.run = run
        self.errors: list[str] = []
        self.events: list[Event] = []
        self.seen = state.setdefault("seen", {})
        self.seeded = state.setdefault("seeded", {})
        self.req = state.setdefault("req", {})
        self.jobs = state.setdefault("jobs", {})
        self._open: dict[str, list] = {}  # repo -> open issues and PRs (one call, shared)
        self._tags: dict[str, str] | None = None

    # --- plumbing -----------------------------------------------------------------------

    def age_s(self, ts: Any) -> float:
        t = epoch(ts)
        return self.now - t if t is not None else 0.0

    def new(self, key: str) -> bool:
        if key in self.seen:
            return False
        self.seen[key] = self.now
        return True

    def emit(self, kind: str, key: str, obj: str, source_at: Any, **fields: Any) -> None:
        self.events.append(
            Event(kind, key, obj, source_at if isinstance(source_at, str) else None, fields)
        )

    def _exec(self, argv: list[str], timeout: int, env: dict | None = None):
        try:
            return self.run(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env=env or self.env,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self.errors.append(f"{argv[0]} {type(exc).__name__}")
            return None

    def gh(self, path: str, raw: bool = False) -> Any:
        """``raw``: the body as text, terminal escapes stripped (a job log carries colour codes,
        and gh refuses to print them without ``--allow-escape-sequences``)."""
        argv = ["gh", "api", path, *(["--allow-escape-sequences"] if raw else [])]
        out = self._exec(argv, 60)
        where = path.split("?", maxsplit=1)[0]
        if out is None:
            return None
        if out.returncode != 0:
            self.errors.append(f"gh {where}: exit {out.returncode}")
            return None
        if raw:
            return _ESCAPES.sub("", out.stdout)
        try:
            return json.loads(out.stdout)
        except ValueError:
            self.errors.append(f"gh {where}: no JSON")
            return None

    def required(self, repo: str, branch: str = "main") -> set[str] | None:
        """The branch's required check names, cached 1 h (``required_checks.sh``); None when the
        script failed and nothing is cached: the caller retries next round, never judges."""
        cache = f"{repo}@{branch}"
        hit = self.req.get(cache)
        if hit and self.now - hit.get("ts", 0) < HOUR:
            return set(hit.get("names") or [])
        out = self._exec(["bash", str(REQUIRED_CHECKS), "--repo", repo, branch], 120)
        if out is None or out.returncode != 0:
            if out is not None:
                self.errors.append(f"required_checks {repo}: exit {out.returncode}")
            return set(hit.get("names") or []) if hit else None
        names = [n for n in out.stdout.splitlines() if n.strip()]
        self.req[cache] = {"ts": self.now, "names": names}
        return set(names)

    def open_items(self, repo: str) -> list | None:
        """Open issues and PRs of ``repo``, newest first; one call per round and repo."""
        if repo not in self._open:
            data = self.gh(
                f"repos/{repo}/issues?state=open&sort=created&direction=desc&per_page=30"
            )
            if data is None:
                return None
            self._open[repo] = data if isinstance(data, list) else []
        return self._open[repo]

    # --- the round ----------------------------------------------------------------------

    def run_all(self) -> list[Event]:
        """Every configured source in turn; one failing source never stops the others."""
        steps = [
            ("red", self.main_red),
            ("queued", self.queued),
            ("issues", self.issues),
            ("rc", self.rc_verdicts),
            ("release_pr", self.release_prs),
            ("prod_release", self.prod_release),
            ("rc_cut", self.rc_cut),
            ("rollout", self.rollout),
            ("rate_limit", self.rate_limit),
            ("pulls", self.pulls),
        ]
        main = self.due is None or "main" in self.due
        on = self.src.get("sessions") not in (None, False)  # {} is on with its defaults
        if on and (self.due is None or "sessions" in self.due):
            try:
                self.session_waiting()
            except Exception as exc:
                self.errors.append(f"source sessions: {type(exc).__name__}")
        for key, step in steps if main else []:
            if self.src.get(key):
                try:
                    step()
                except Exception as exc:
                    self.errors.append(f"source {key}: {type(exc).__name__}")
        if main:
            self.delivery_broken()
        if main and (self.src.get("rc") or {}).get("trusted_authors"):
            try:
                self.red_markers()
            except Exception as exc:
                self.errors.append(f"source rc markers: {type(exc).__name__}")
        if self.local_checks and main:
            try:
                self.local()
            except Exception as exc:
                self.errors.append(f"local checks: {type(exc).__name__}")
        self.error_event()
        self.prune()
        return self.events

    def main_red(self) -> None:
        for entry in self.src.get("red") or []:
            repo = entry["repo"]
            branch = entry.get("branch") or "main"
            relevant = re.compile(entry["relevant"]) if entry.get("relevant") else None
            never = set(entry.get("never_red") or [])
            data = self.gh(f"repos/{repo}/actions/runs?branch={branch}&status=failure&per_page=5")
            if data is None or self._first_red(repo, branch, data):
                continue  # a gh failure: the next round reads again, the first round stays unseeded
            done: set[str] = set()  # the list comes newest first: per workflow only the newest
            for run in data.get("workflow_runs", []):
                key = f"red:{repo}:{run['id']}"
                if run.get("event") not in ("push", "schedule") or run.get("name") in never:
                    continue
                if run.get("name") in done:
                    self.seen.setdefault(key, self.now)
                    continue
                done.add(run.get("name"))
                if self.age_s(run.get("created_at")) > 24 * HOUR or key in self.seen:
                    continue
                why = "list" if relevant and relevant.match(run.get("name") or "") else None
                if why is None:
                    names = self.required(repo, branch)
                    if names is None:
                        continue  # required checks unreadable: next round judges the run
                    jk = str(run["id"])
                    if jk not in self.jobs:
                        j = self.gh(
                            f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100"
                        )
                        if j is None:
                            continue  # next round tries again
                        self.jobs[jk] = {
                            "ts": self.now,
                            "red": [
                                x.get("name")
                                for x in j.get("jobs", [])
                                if x.get("conclusion") in RED
                            ],
                        }
                    hit = sorted(set(self.jobs[jk]["red"]) & names)
                    if not hit:
                        self.seen[key] = self.now
                        continue
                    why = "required: " + ", ".join(name_of(h) for h in hit)
                prefix = entry.get("repair_branch_prefix")
                if prefix and self.under_repair(repo, branch, prefix, run, key):
                    continue
                self.new(key)
                self.emit(
                    "main_red",
                    key,
                    f"run:{run['id']}",
                    run.get("created_at"),
                    repo=repo,
                    workflow=name_of(run.get("name")),
                    event=token_of(run.get("event")),
                    sha=str(run.get("head_sha") or "")[:7],
                    why=why,
                    run_id=int(run["id"]),
                    **self.culprit(repo, run.get("head_sha")),
                )

    def under_repair(self, repo: str, branch: str, prefix: str, run: dict, key: str) -> bool:
        """Whether a red run is held back for an automatic repair; a green run settles it."""
        pulls = self.gh(f"repos/{repo}/pulls?state=all&sort=created&direction=desc&per_page=20")
        red_at = str(run.get("created_at") or "")
        ages = [
            self.age_s(p.get("created_at"))
            for p in (pulls if isinstance(pulls, list) else [])
            if str((p.get("head") or {}).get("ref") or "").startswith(prefix)
            and ((p.get("head") or {}).get("repo") or {}).get("full_name") == repo
            and (p.get("state") == "open" or str(p.get("merged_at") or "") > red_at)
        ]
        if not ages:  # the repair opens its pull request only after the run finished
            return self.age_s(run.get("updated_at") or red_at) < REPAIR_GRACE_S
        # read also past the wait: a run that went green in between is no news any more
        later = self.gh(
            f"repos/{repo}/actions/workflows/{int(run.get('workflow_id') or 0)}/runs"
            f"?branch={branch}&status=success&per_page=1"
        )
        green = ((later or {}).get("workflow_runs") or [{}])[0]
        if str(green.get("created_at") or "") > red_at:
            self.seen[key] = self.now
            return True
        return min(ages) < REPAIR_WAIT_S

    def by(self, source: str, run: dict) -> dict[str, str]:
        """``{by: <token>}`` from the run's title through ``sources.<source>.requested_by_rx``
        (group 1, one plain token), else {}: who dispatched the run, or ``schedule``/``push``."""
        rx = (self.src.get(source) or {}).get("requested_by_rx")
        if not isinstance(rx, str) or not rx:
            return {}
        try:
            found = re.search(rx, str(run.get("display_title") or ""))
        except re.error:
            return {}
        token = found.group(1) if found and found.groups() else ""
        return {"by": token} if token and re.match(r"^[A-Za-z0-9_.-]{1,64}$", token) else {}

    def story_key(self, branch: Any, title: Any = None) -> str | None:
        """The story key of a head branch, else of a title (which only matches)."""
        for text in (branch, title):
            found = self.key_rx.search(str(text or ""))
            if found and _KEY.match(found.group(0)):
                return found.group(0)
        return None

    def culprit(self, repo: str, sha: Any) -> dict[str, Any]:
        """The pull request a red push run's head commit came from: ``{pr, story}``, else {}. A read
        failure stays quiet: the event goes on without them and its route names ``epic unknown``."""
        if not (isinstance(sha, str) and _SHA.match(sha)):
            return {}
        out = self._exec(["gh", "api", f"repos/{repo}/commits/{sha}/pulls"], 60)
        try:
            pulls = json.loads(out.stdout) if out is not None and out.returncode == 0 else None
        except ValueError:
            pulls = None
        for pr in pulls if isinstance(pulls, list) else []:
            if not isinstance(pr, dict) or not isinstance(pr.get("number"), int):
                continue
            key = self.story_key((pr.get("head") or {}).get("ref"), pr.get("title"))
            return {"pr": int(pr["number"]), **({"story": key} if key else {})}
        return {}

    def red_markers(self) -> None:
        """``main_red`` from the RC suite's issue marker (module docstring)."""
        cfg = self.src.get("rc") or {}
        repo = cfg.get("repo")
        trusted = set(cfg.get("trusted_authors") or [])
        # its own list by update time: the RC suite keeps one issue open and rewrites its marker,
        # and the shared list (newest 30 by creation) loses a long-open issue behind newer PRs
        listed = (
            self.gh(f"repos/{repo}/issues?state=open&sort=updated&direction=desc&per_page=20")
            if repo
            else None
        )
        for issue in listed if isinstance(listed, list) else []:
            if not isinstance(issue, dict):
                continue
            if "pull_request" in issue or (issue.get("user") or {}).get("login") not in trusted:
                continue
            for doc in self.main_red_docs(issue):
                self._red_marker(repo, issue, doc)

    @staticmethod
    def main_red_docs(issue: dict) -> list[dict]:
        """The ``main_red`` markers of an issue that name a run."""
        docs = []
        # one marker per lane (rc, night) in the same issue: each lane rewrites only its own block
        for found in _MARKER.finditer(str(issue.get("body") or "")):
            # the writer escapes < and > in the issue body (an HTML comment ends at the first >)
            text = found.group(1)
            text = text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
            try:
                doc = json.loads(text)
            except ValueError:
                continue
            if not isinstance(doc, dict) or doc.get("kind") != "main_red":
                continue
            run = doc.get("run")
            if isinstance(run, int) and not isinstance(run, bool) and run > 0:
                docs.append(doc)
        return docs

    def _red_marker(self, repo: str, issue: dict, doc: dict) -> None:
        """One ``main_red`` for one marker block of the issue, unless its run was seen."""
        run = doc["run"]
        key = f"marker:{repo}:{run}"
        if not self._say(key, False):
            return  # seen (and refreshed while the issue stays open)
        failing = doc.get("failing")
        ids = (
            [i for i in failing if isinstance(i, str) and _NODE_ID.match(i)]
            if isinstance(failing, list)
            else []
        )
        sha = str(doc.get("sha") or "")
        epics = doc.get("epics")
        self.emit(
            "main_red",
            key,
            f"run:{run}",
            issue.get("updated_at"),
            repo=repo,
            sha=sha[:7] if re.match(r"^[0-9a-f]{7,40}$", sha) else "?",
            failing=ids[:MARKER_IDS],
            unreadable=not ids,
            run_id=run,
            epics=[e for e in epics if isinstance(e, str) and _KEY.match(e)][:5]
            if isinstance(epics, list)
            else [],
            lane=token_of(doc.get("lane")),
            origin="marker",
        )

    # --- pull requests ------------------------------------------------------------------

    def graphql(self, query: str, **variables: str) -> Any:
        argv = ["gh", "api", "graphql", "-f", f"query={query}"]
        for k, v in variables.items():
            argv += ["-f", f"{k}={v}"]
        out = self._exec(argv, 60)
        if out is None:
            return None
        if out.returncode != 0:
            self.errors.append(f"gh graphql: exit {out.returncode}")
            return None
        try:
            data = json.loads(out.stdout)
        except ValueError:
            self.errors.append("gh graphql: no JSON")
            return None
        return data if isinstance(data, dict) else None

    def pulls(self) -> None:
        """PR state transitions (module docstring), one GraphQL query per repo and round."""
        scripts = str(Path(__file__).resolve().parent.parent)
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import flow_report  # noqa: PLC0415  (the verdict rule arm_pr.sh judges by)

        cfg = self.src.get("pulls") or {}
        review = re.compile(cfg.get("review_rx") or "review", re.IGNORECASE)
        window = float(cfg.get("merged_window", 2)) * HOUR
        for repo in cfg.get("repos") or []:
            owner, name = repo.split("/", 1)
            known = self.st.setdefault("pulls_open", {})
            data = self.graphql(pulls_query(known.get(repo) or []), owner=owner, name=name)
            node = ((data or {}).get("data") or {}).get("repository")
            if not isinstance(node, dict):
                continue
            seed = f"pulls:{repo}"
            first = not self.seeded.get(seed)
            unread = False
            opened = []
            for pr in (node.get("open") or {}).get("nodes") or []:
                if not (isinstance(pr, dict) and isinstance(pr.get("number"), int)):
                    continue
                opened.append(pr["number"])
                names = self.required(repo, pr.get("baseRefName") or "main")
                if names is None:
                    unread = True  # required checks unreadable: the next round judges this PR
                    continue
                flags = with_required(pr, node.get(f"pr{pr['number']}"))
                self._pr_state(repo, pr, first, review, flow_report, names, flags)
            known[repo] = opened
            for pr in (node.get("merged") or {}).get("nodes") or []:
                if not (isinstance(pr, dict) and isinstance(pr.get("number"), int)):
                    continue
                n = pr["number"]
                key = f"prmerged:{repo}#{n}"
                if self.age_s(pr.get("mergedAt")) > window or not self.new(key) or first:
                    continue
                oid = str((pr.get("mergeCommit") or {}).get("oid") or "")
                self._pr_emit(
                    "pr_merged",
                    key,
                    repo,
                    pr,
                    pr.get("mergedAt"),
                    sha=oid[:7] if _SHA.match(oid) else "?",
                )
            if not unread:  # a first round that could not judge a PR stays the silent one
                self.seeded[seed] = True

    def _pr_emit(self, kind: str, key: str, repo: str, pr: dict, at: Any, **fields: Any) -> None:
        story = self.story_key(pr.get("headRefName"), pr.get("title"))
        self.emit(
            kind,
            key,
            f"pr:{repo}#{int(pr['number'])}",
            at,
            repo=repo,
            number=int(pr["number"]),
            **({"story": story} if story else {}),
            **fields,
        )

    def _say(self, key: str, first: bool) -> bool:
        """A transition: a key not seen before, outside the silent first round. A key already seen
        is refreshed: a state that stays (a PR green for weeks) never ages out and fires again."""
        if key in self.seen:
            self.seen[key] = self.now
            return False
        self.seen[key] = self.now
        return not first

    def _codex_unread(self, repo: str, number: int, head: str, check: Any) -> bool:
        """Whether a red Codex check judged nothing: its sticky comment carries ``VERDICT:DRAFT`` for
        this head. Only a bot's comment counts; an unreadable list is no proof, so the line goes out."""
        if "codex" not in str(check or "").lower():
            return False
        rows = self.gh(f"repos/{repo}/issues/{int(number)}/comments?per_page=100")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or (row.get("user") or {}).get("type") != "Bot":
                continue
            body = str(row.get("body") or "")
            if CODEX_COMMENT in body and "<!-- VERDICT:DRAFT -->" in body and head in body:
                return True
        return False

    def _pr_state(
        self,
        repo: str,
        pr: dict,
        first: bool,
        review: re.Pattern,
        fr: Any,
        names: set[str],
        flags: bool = True,
    ) -> None:
        """One PR's transitions; ``flags`` False: its ``isRequired`` are unread this round (a PR
        new since the last round), so no ``pr_green`` yet: ``arm_pr.sh`` may still judge it
        pending."""
        n, head = pr["number"], str(pr.get("headRefOid") or "")
        if not _SHA.match(head):
            return
        at = iso(self.now)
        if pr.get("mergeable") == "CONFLICTING" and self._say(f"prconf:{repo}#{n}:{head}", first):
            self._pr_emit("pr_conflict", f"prconf:{repo}#{n}:{head}", repo, pr, at, sha=head[:7])
        commit = (((pr.get("commits") or {}).get("nodes") or [{}])[0] or {}).get("commit") or {}
        if commit.get("oid") != head:
            return
        rollup = (commit.get("statusCheckRollup") or {}).get("contexts") or {}
        nodes = newest([c for c in rollup.get("nodes") or [] if isinstance(c, dict)])
        for raw in nodes:
            check = raw.get("name") or raw.get("context")
            verdict = fr.context_class(raw)
            cid = raw.get("databaseId") if isinstance(raw.get("databaseId"), int) else None
            ident = cid if cid is not None else f"{head}:{event_id(str(check))}"
            # a check name reaches the line only when the repo's rules require it or the review
            # pattern matches it in full; any other name is the PR's own text (a workflow it adds)
            known = check in names or review.fullmatch(str(check or ""))
            extra = {
                "check": name_of(check) if known else "check",
                **({"check_id": cid} if cid else {}),
            }
            if review.search(str(check or "")):
                key = f"prrev:{repo}#{n}:{ident}"
                if (
                    verdict != "pending"
                    and self._say(key, first)
                    and not (verdict == "fail" and self._codex_unread(repo, n, head, check))
                ):
                    self._pr_emit("pr_review_verdict", key, repo, pr, at, verdict=verdict, **extra)
                continue
            key = f"prred:{repo}#{n}:{ident}"
            required = not names or check in names or raw.get("isRequired") is True
            if pr.get("isDraft") is True:
                continue  # not marked seen: still red when the PR is ready, it is news then
            if verdict == "fail" and required and self._say(key, first):
                self._pr_emit("pr_checks_red", key, repo, pr, at, **extra)
        judged = dict(commit, statusCheckRollup={"contexts": {"nodes": nodes}})
        contexts = fr.head_contexts(dict(pr, commits={"nodes": [{"commit": judged}]}))
        verdict, _fails = fr.pr_verdict(contexts, sorted(names))
        if flags and verdict == "pass" and self._say(f"prgreen:{repo}#{n}:{head}", first):
            self._pr_emit("pr_green", f"prgreen:{repo}#{n}:{head}", repo, pr, at, sha=head[:7])

    def _first_red(self, repo: str, branch: str, data: dict) -> bool:
        """The first round per repo and branch records its red runs silently: a fresh poller would
        otherwise report every red run of the last day, also one a later green run already fixed."""
        seed = f"red:{repo}@{branch}"
        if self.seeded.get(seed):
            return False
        for run in data.get("workflow_runs", []):
            self.seen.setdefault(f"red:{repo}:{run['id']}", self.now)
        self.seeded[seed] = True
        return True

    def _still_queued(self, repo: str, run: dict) -> bool | None:
        """Whether a queued list entry is a hang: None when a read failed (the next round reads
        again). The list keeps finished runs, and a run reads ``queued`` while one job waits for a
        runner and the others run: only a run none of whose jobs has started counts."""
        one = self.gh(f"repos/{repo}/actions/runs/{int(run['id'])}")
        if one is None:
            return None
        if one.get("status") != "queued":
            return False  # a stale list entry
        jobs = self.gh(
            f"repos/{repo}/actions/runs/{int(run['id'])}/jobs?filter=latest&per_page=100"
        )
        if not isinstance(jobs, dict):
            return None
        if any(j.get("status") in ("in_progress", "completed") for j in jobs.get("jobs") or []):
            return False
        if self.age_s(run.get("created_at")) > DAY and jobs.get("total_count") == 0:
            # Queued for a day with no job: a run the forge can neither start nor cancel.
            print(f"events: ghost run {repo} {int(run['id'])} skipped", file=sys.stderr)
            return False
        return True

    def queued(self) -> None:
        cfg = self.src.get("queued") or {}
        repo = cfg["repo"]
        data = self.gh(f"repos/{repo}/actions/runs?status=queued&per_page=100")
        runs = (data or {}).get("workflow_runs", [])
        limits = cfg.get("limits") or {}
        checks = int(cfg.get("recheck_max", 5))
        # The repo's own runs spend the re-read budget first: a full queue of pull request runs
        # (a digest) never delays a stuck push or schedule run (a line of its own).
        for run in sorted(runs, key=lambda r: r.get("event") not in TRUSTED_EVENTS):
            mins = int(self.age_s(run.get("created_at")) // 60)
            limit = limits.get(run.get("name"), cfg.get("limit_min", 60))
            key = f"hang:{repo}:{run['id']}"
            if mins <= limit or key in self.seen:
                continue
            # The queued list carries runs that already finished: one read of the run itself
            # decides, for at most ``recheck_max`` candidates a round (the rest wait a round).
            if checks <= 0:
                continue
            checks -= 1
            still = self._still_queued(repo, run)
            if still is None:
                continue  # unreadable: the next round reads again
            if not still:
                self.seen[key] = self.now  # never a hang: not read again
                continue
            if self.new(key):
                self._hang(repo, run, key, mins)

    def _hang(self, repo: str, run: dict, key: str, mins: int) -> None:
        """One queued run past its limit: ``run_queued_long`` for a run of the repo's own events,
        ``pr_run_queued_long`` (to the epic's master as a digest by default, ``story`` from the
        head branch) for a pull request's run."""
        event = run.get("event")
        head = (run.get("head_repository") or {}).get("full_name")
        # A fork's pull_request run names its own workflow and branch: only a run the repo itself
        # started, or a pull request from one of its own branches, shows them; a fork shows the id.
        own = event in TRUSTED_EVENTS or (event in PR_EVENTS and head == repo)
        story = self.story_key(run.get("head_branch"))  # epic_master finds its master over it
        self.emit(
            "pr_run_queued_long" if event in PR_EVENTS else "run_queued_long",
            key,
            f"run:{run['id']}",
            run.get("created_at"),
            repo=repo,
            workflow=name_of(run.get("name"))
            if own
            else f"workflow {int(run.get('workflow_id') or 0)}",
            mins=mins,
            event=token_of(event),
            branch=token_of(run.get("head_branch")) if own else "?",
            run_id=int(run["id"]),
            **(self.by("queued", run) if own else {}),
            **({"story": story} if own and event in PR_EVENTS and story else {}),
        )

    def issues(self) -> None:
        cfg = self.src.get("issues") or {}
        skip = set(cfg.get("skip_authors") or [])
        quiet = set(cfg.get("skip_labels") or [])
        rc = self.src.get("rc") or {}
        trusted = set(rc.get("trusted_authors") or [])
        for repo in cfg.get("repos") or []:
            data = self.open_items(repo)
            if data is None:
                continue
            first = not self.seeded.get(repo)
            for i in data:
                if "pull_request" in i or (i.get("user") or {}).get("login") in skip:
                    continue
                key = f"issue:{repo}#{i['number']}"
                if self.age_s(i.get("created_at")) > KEEP_S - HOUR:
                    self.seen[key] = self.now  # older than the dedupe window: never news again
                    continue
                by_bot = (i.get("user") or {}).get("login") in trusted
                marked = by_bot and repo == rc.get("repo") and self.main_red_docs(i)
                labels = {x.get("name") for x in i.get("labels") or [] if isinstance(x, dict)}
                if self.new(key) and not first and not marked and not labels & quiet:
                    self.emit(
                        "issue_new",
                        key,
                        f"issue:{repo}#{i['number']}",
                        i.get("created_at"),
                        repo=repo,
                        number=int(i["number"]),
                        **({"title": name_of(i.get("title"))} if by_bot else {}),
                    )
            self.seeded[repo] = True

    # --- release candidates -------------------------------------------------------------

    def rc_tags(self) -> dict[str, str]:
        if self._tags is None:
            cfg = self.src.get("rc") or {}
            self._tags = {}
            clone = os.path.expanduser(cfg.get("clone") or self.root)
            out = self._exec(
                [
                    "git",
                    "-C",
                    clone,
                    "ls-remote",
                    "--tags",
                    "origin",
                    cfg.get("tag_refs") or "refs/tags/*",
                ],
                60,
            )
            if out is None:
                return self._tags
            if out.returncode != 0:
                self.errors.append(f"git ls-remote: exit {out.returncode}")
            for line in out.stdout.splitlines():
                sha, _, ref = line.partition("\t")
                tag = ref[len("refs/tags/") :] if ref.startswith("refs/tags/") else ref
                self._tags[sha] = (
                    tag[:-3] if tag.endswith("^{}") else tag
                )  # ^{} follows the tag object
        return self._tags

    def rc_plan(self, repo: str, run_id: Any, plan_job: str) -> dict | None:
        """``{"target", "sha", "red_jobs"}`` from the plan job's log; None: a gh failure."""
        j = self.gh(f"repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=30")
        if j is None:
            return None
        jobs = j.get("jobs", [])
        info: dict[str, Any] = {
            "red_jobs": sorted(
                {name_of(x.get("name")) for x in jobs if x.get("conclusion") in RED}
            )
        }
        job = next((x for x in jobs if x.get("name") == plan_job), None)
        if job is None:
            return info
        before = len(self.errors)
        log = self.gh(f"repos/{repo}/actions/jobs/{job['id']}/logs", raw=True)
        if log is None and job.get("conclusion") in ("cancelled", "skipped"):
            del self.errors[before:]  # the plan never ran: no log, no target, silent
            return info
        if log is None:
            return None
        for line in log.splitlines():
            m = re.search(r'(\{"lane".*"target".*\})\s*$', line)
            if m:
                with contextlib.suppress(ValueError):
                    info.update(json.loads(m.group(1)))
            m = re.search(r"\bREF: ([0-9a-f]{40})\s*$", line)
            if m:
                info.setdefault("ref", m.group(1))
        return info

    def rc_status(self, repo: str, sha: str, run_id: Any, contexts: list[str]) -> str | None:
        """The verdict of run ``run_id`` on ``sha`` under the first of ``contexts`` present."""
        sts = self.gh(f"repos/{repo}/commits/{sha}/statuses?per_page=100") or []
        ours = [x for x in sts if f"/runs/{run_id}/" in (x.get("target_url") or "") + "/"]
        for context in contexts:
            hit = [x for x in ours if x.get("context") == context]
            if hit:  # the list is newest first: the first is the current state
                return VERDICT.get(hit[0].get("state"))
        return None

    def rc_verdicts(self) -> None:
        cfg = self.src["rc"]
        repo = cfg["repo"]
        tag_re = re.compile(cfg.get("tag_pattern") or r"^v\d+\.\d+\.\d+-rc\.\d+$")
        titles = cfg.get("issue_titles") or {}
        data = self.gh(
            f"repos/{repo}/actions/workflows/{cfg['workflow']}/runs?event=workflow_dispatch&status=completed&per_page=5"
        )
        first = data is not None and not self.seeded.get("rc")  # the first round records silently
        tries = self.st.setdefault("rctry", {})
        for run in (data or {}).get("workflow_runs", []):
            key, rid = f"rc:{repo}:{run['id']}", str(run["id"])
            if key in self.seen:
                continue
            if first or self.age_s(run.get("updated_at") or run.get("created_at")) > 24 * HOUR:
                self.seen[key] = self.now
                continue
            info = self.rc_plan(repo, run["id"], cfg.get("plan_job") or "Suite plan")
            if info is None:
                tries[rid] = tries.get(rid, 0) + 1
                if tries[rid] < 3:
                    continue  # a gh failure: two more rounds, then report with "?"
                info = {"unread": True}
            tries.pop(rid, None)
            sha = info.get("sha") or info.get("ref")
            sha = sha if isinstance(sha, str) and _SHA.match(sha) else None
            tags = self.rc_tags() if sha else {}
            if not info.get("unread") and info.get("target") != "rc" and sha not in tags:
                self.seen[key] = self.now
                continue  # no release candidate
            verdict = (
                self.rc_status(repo, sha, run["id"], cfg.get("status_contexts") or [])
                if sha
                else None
            )
            verdict = verdict or {"success": "green", "failure": "red"}.get(
                run.get("conclusion"), "infra"
            )
            tag = tags.get(sha or "")
            tag = tag if tag and tag_re.match(tag) else (sha[:7] if sha else "?")
            self.seen[key] = self.now
            fields: dict[str, Any] = {
                "repo": repo,
                "tag": tag,
                "verdict": verdict,
                "run_id": int(run["id"]),
                "lane": token_of(info.get("lane")),
                **self.by("rc", run),
            }
            if info.get("unread"):
                fields["unread"] = True
            if verdict != "green":
                issue = self.open_issue(repo, titles.get(verdict))
                if issue:
                    fields["issue"] = issue
                else:
                    fields["jobs"] = info.get("red_jobs") or []
            kind = "rc_verdict_green" if verdict == "green" else "rc_verdict_red"
            self.emit(kind, key, f"run:{run['id']}", run.get("updated_at"), **fields)
        if data is not None:
            self.seeded["rc"] = True
        for k in [k for k in tries if f"rc:{repo}:{k}" in self.seen]:
            del tries[k]

    def open_issue(self, repo: str, title: str | None) -> int | None:
        if not title:
            return None
        for i in self.open_items(repo) or []:
            if "pull_request" not in i and i.get("title") == title:
                return int(i["number"])
        return None

    def release_prs(self) -> None:
        cfg = self.src["release_pr"]
        repo = cfg["repo"]
        wait = int(cfg.get("wait_min", 30))
        rc_tag = re.compile(
            (self.src.get("rc") or {}).get("tag_pattern") or r"^v\d+\.\d+\.\d+-rc\.\d+$"
        )
        prod_tag = re.compile(cfg.get("prod_tag_pattern") or PROD_TAG)
        pats = [
            ("release_pr_blocked", cfg.get("rc_title"), rc_tag),
            ("prod_gate_blocked", cfg.get("prod_title"), prod_tag),
        ]
        # the open PRs on their own (not the shared issue list): a busy repo pushes a release PR
        # past the newest 30 issues; the list carries each head sha, so no call per PR
        pulls = self.gh(f"repos/{repo}/pulls?state=open&per_page=100")
        for pr in pulls if isinstance(pulls, list) else []:
            if not (pr.get("user") or {}).get("login", "").endswith("[bot]"):
                continue
            match = None
            for kind, pat, tag_re in pats:
                m = re.match(pat, pr.get("title") or "") if pat else None
                if m and tag_re.match(m.group(1)):
                    match = (kind, m.group(1))
                    break
            if not match:
                continue
            kind, tag = match
            n = int(pr["number"])
            mins = int(self.age_s(pr.get("created_at")) // 60)
            key = f"rchang:{repo}:pr:{n}:age"
            if mins > KEEP_S // 60 - 60:
                self.seen[key] = self.now  # older than the dedupe window: reported long ago
            if mins > wait and self.new(key):
                self.emit(
                    kind,
                    key,
                    f"pr:{repo}#{n}",
                    pr.get("created_at"),
                    repo=repo,
                    number=n,
                    tag=tag,
                    mins=mins,
                )
            head = (pr.get("head") or {}).get("sha")
            if not head:
                continue
            names = self.required(repo, (pr.get("base") or {}).get("ref") or "main")
            if names is None:
                continue  # required checks unreadable: next round
            cr = self.gh(f"repos/{repo}/commits/{head}/check-runs?filter=latest&per_page=100")
            for c in (cr or {}).get("check_runs", []):
                key = f"rchang:{repo}:pr:{n}:{c.get('id')}"
                if (
                    c.get("conclusion") in RED
                    and (not names or c.get("name") in names)
                    and self.new(key)
                ):
                    self.emit(
                        kind,
                        key,
                        f"pr:{repo}#{n}",
                        c.get("completed_at"),
                        repo=repo,
                        number=n,
                        tag=tag,
                        check=name_of(c.get("name")),
                        check_id=int(c["id"]),
                    )

    def prod_release(self) -> None:
        """``prod_gate_blocked`` from the release workflow's tag-push runs (docstring above)."""
        cfg = self.src["prod_release"]
        repo, workflow = cfg["repo"], cfg["workflow"]
        wait = int(cfg.get("wait_min", 30))
        gate = cfg.get("gate_job")
        tag_re = re.compile(cfg.get("tag_pattern") or PROD_TAG)
        data = self.gh(f"repos/{repo}/actions/workflows/{workflow}/runs?event=push&per_page=20")
        if data is None:
            return  # a gh failure: the next round reads again, the first round stays unseeded
        seed = f"prod_release:{repo}:{workflow}"
        first = not self.seeded.get(seed)
        for run in data.get("workflow_runs", []):
            tag = str(run.get("head_branch") or "")
            if run.get("event") != "push" or not (
                _SAFE_TOKEN.match(tag) and tag_re.fullmatch(tag)
            ):
                continue
            # a re-run keeps the run id: each attempt is its own finding
            key = f"prod:{repo}:{run['id']}:{int(run.get('run_attempt') or 1)}"
            started = run.get("run_started_at") or run.get("created_at")
            fields: dict[str, Any] = {"repo": repo, "tag": tag, "run_id": int(run["id"])}
            if run.get("status") == "completed":
                if key in self.seen:
                    continue
                if (
                    first
                    or run.get("conclusion") not in (*RED, "startup_failure")
                    or self.age_s(run.get("updated_at") or started) > 24 * HOUR
                ):
                    self.seen[key] = self.now
                    continue
                j = self.gh(
                    f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100"
                )
                if j is None:
                    continue  # next round reads the jobs again
                red = [
                    str(x.get("name") or "")
                    for x in j.get("jobs", [])
                    if x.get("conclusion") in RED
                ]
                fields["conclusion"] = token_of(run.get("conclusion"))
                fields["jobs"] = [name_of(n) for n in sorted(red, key=lambda n: (n != gate, n))]
                if gate in red:
                    fields["gate"] = name_of(gate)
                when = run.get("updated_at")
            else:
                key += ":wait"  # a run that waited and then turns red is reported twice
                mins = int(self.age_s(started) // 60)
                if mins <= wait or key in self.seen:
                    continue
                fields["mins"], fields["status"] = mins, token_of(run.get("status"))
                when = started
            self.new(key)
            self.emit("prod_gate_blocked", key, f"run:{run['id']}", when, **fields)
        self.seeded[seed] = True

    def rc_cut(self) -> None:
        cfg = self.src["rc_cut"]
        repo = cfg["repo"]
        wait = int(cfg.get("wait_min", 30))
        data = self.gh(
            f"repos/{repo}/actions/workflows/{cfg['workflow']}/runs?status=in_progress&per_page=3"
        )
        for run in (data or {}).get("workflow_runs", []):
            key = f"rchang:{repo}:cut:{run['id']}"
            if self.age_s(run.get("created_at")) < wait * 60 or key in self.seen:
                continue
            j = self.gh(f"repos/{repo}/actions/runs/{run['id']}/jobs?filter=latest&per_page=30")
            for job in (j or {}).get("jobs", []):
                if (
                    job.get("name") == cfg.get("job")
                    and job.get("status") == "in_progress"
                    and job.get("started_at")
                ):
                    mins = int(self.age_s(job["started_at"]) // 60)
                    if mins > wait and self.new(key):
                        self.emit(
                            "rc_cut_waiting",
                            key,
                            f"run:{run['id']}",
                            job["started_at"],
                            repo=repo,
                            mins=mins,
                            run_id=int(run["id"]),
                            **self.by("rc_cut", run),
                        )

    def rollout(self) -> None:  # noqa: PLR0912
        cfg = self.src["rollout"]
        kcfg = os.path.expanduser(cfg.get("kubeconfig") or "")
        if not kcfg or not os.path.isfile(kcfg):
            return
        env = {
            "HOME": self.env.get("HOME", ""),
            "PATH": self.env.get("PATH", ""),
            "KUBECONFIG": kcfg,
        }
        out = self._exec(
            [
                "kubectl",
                "get",
                "jobs,deployments",
                "-n",
                cfg["namespace"],
                "-o",
                "json",
                "--request-timeout=20s",
            ],
            40,
            env,
        )
        if out is None:
            return
        try:
            items = json.loads(out.stdout).get("items", []) if out.returncode == 0 else None
        except ValueError:
            items = None
        if items is None:
            self.errors.append(f"kubectl: exit {out.returncode}")
            return
        for it in items:
            meta, conds = it.get("metadata", {}), (it.get("status") or {}).get("conditions") or []
            name = str(meta.get("name") or "")
            if not _K8S.match(name):
                continue
            if it.get("kind") == "Job":
                if any(o.get("kind") == "CronJob" for o in meta.get("ownerReferences") or []):
                    continue
                for c in conds:
                    when = c.get("lastTransitionTime") or iso(self.now)
                    key = f"stg:job:{meta.get('uid')}"
                    if (
                        c.get("type") == "Failed"
                        and c.get("status") == "True"
                        and self.age_s(when) < 24 * HOUR
                        and self.new(key)
                    ):
                        reason = (
                            c.get("reason") if _REASON.match(str(c.get("reason") or "")) else "?"
                        )
                        self.emit(
                            "rollout_stuck",
                            key,
                            f"job:{name}",
                            when,
                            what="job",
                            name=name,
                            reason=reason,
                        )
            elif it.get("kind") == "Deployment":
                for c in conds:
                    key = f"stg:deploy:{name}:{meta.get('generation')}"
                    if (
                        c.get("type") == "Progressing"
                        and c.get("reason") == "ProgressDeadlineExceeded"
                        and self.new(key)
                    ):
                        since = (
                            c.get("lastUpdateTime")
                            if _ISO.match(str(c.get("lastUpdateTime") or ""))
                            else "?"
                        )
                        self.emit(
                            "rollout_stuck",
                            key,
                            f"deployment:{name}",
                            c.get("lastUpdateTime"),
                            what="deployment",
                            name=name,
                            since=since,
                        )

    def rate_limit(self) -> None:
        if self.now - self.st.get("rate_ts", 0) < HOUR:
            return
        data = self.gh("rate_limit")
        left = ((data or {}).get("resources") or {}).get("core", {}).get("remaining")
        if not isinstance(left, int):
            return
        self.st["rate_ts"] = self.now
        cfg = self.src.get("rate_limit")
        below = cfg.get("below", RATE_BELOW) if isinstance(cfg, dict) else RATE_BELOW
        low, was = left < below, bool(self.st.get("rate_low"))
        self.st["rate_low"] = low
        if low or was:
            self.emit(
                "rate_limit",
                f"rate:{int(self.now // HOUR)}",
                "rate_limit",
                iso(self.now),
                remaining=left,
                **({} if low else {"recovered": True}),
            )

    def delivery_broken(self) -> None:
        found = broken_delivery(self.ledger)
        if found and self.new(f"delivery:{found['since']}"):
            self.emit(
                "delivery_broken",
                f"delivery:{found['since']}",
                "board delivery",
                found["since"],
                since=found["since"],
                reason=name_of(found["reason"], 80),
            )

    def session_waiting(self) -> None:
        """One sample of the sessions: an episode per waiting session, one event per prompt."""
        cfg = self.src.get("sessions")
        cfg = cfg if isinstance(cfg, dict) else {}
        waiting = set(cfg.get("waiting") or WAITING)
        try:
            rows = self.list_sessions()
        except Exception as exc:  # the class only: the CLI's error text is not ours to repeat
            self.errors.append(f"claude agents: {type(exc).__name__}")
            return
        episodes = self.st.setdefault("prompts", {})
        present = set()
        projects = Path(self.env.get("HOME") or Path.home()) / ".claude" / "projects"
        windows: dict[int, str] | None = None
        for row in rows:
            sid = str(row.get("sessionId") or "")
            if not _SESSION_ID.match(sid):
                continue
            present.add(sid)
            what = row.get("waitingFor")
            if what not in waiting:
                episodes.pop(sid, None)  # answered, or never waiting: closed without a line
                continue
            hit = pending_tool_use(projects, sid)
            if hit and not _SAFE_TOKEN.match(hit[0]):
                hit = None
            open_ep = episodes.get(sid)
            key = self.prompt_key(sid, what, hit, open_ep)
            if not open_ep or open_ep.get("key") != key:
                episodes[sid] = {
                    "key": key,
                    "first": self.now,
                    "waiting": what,
                    "fallback": not hit,
                }
                continue
            seen_key = f"prompt:{key}"
            repeat = seen_key in self.seen
            if repeat and not self.repeat_due(open_ep):
                continue
            self.new(seen_key)
            open_ep["told"] = self.now
            open_ep["repeats"] = open_ep.get("repeats", -1) + 1
            if windows is None:
                windows = self.tmux_windows()
            fields = {
                "session": session_label(row.get("name"), sid),
                "sid": sid,
                "tool": tool_label(hit[1] if hit else ""),
                "waiting": what,
            }
            window = window_label(self.window_of(row.get("pid"), windows))
            if window:
                fields["window"] = window
            if repeat:
                fields["waited_min"] = int((self.now - open_ep["first"]) // 60)
                starter = self.starter_of(str(row.get("name") or ""), sid, rows)
                if starter:
                    fields["starter_sid"] = starter
            # the fold object is the prompt: a new prompt of the same session is a new line
            self.emit(
                "permission_prompt",
                f"{seen_key}:r{open_ep['repeats']}" if repeat else seen_key,
                f"prompt:{event_id(seen_key)}",
                iso(open_ep["first"]),
                **fields,
            )
        for sid in [s for s in episodes if s not in present]:
            del episodes[sid]

    def repeat_due(self, open_ep: dict) -> bool:
        """Whether a reported prompt that is still open is reported again now. An episode without
        ``told`` was opened by a call that had been answered before: never."""
        told = open_ep.get("told")
        if told is None:
            return False
        wait = REPEAT_EVERY_S if open_ep.get("repeats") else REPEAT_FIRST_S
        return self.now - told >= wait

    def starter_of(self, name: str, sid: str, rows: list[dict]) -> str | None:
        """The session id of the live session that started worker ``name`` (the launcher's
        ``<name>.json``, ``worker_supervisor.py``): by its recorded id, else by its name, since a
        restarted starter has a new id. None for a session no launcher started."""
        if not _SESSION_NAME.match(name):
            return None
        home = Path(self.env.get("HOME") or Path.home())
        folder = self.env.get("WE_WORKER_STATE_DIR") or home / ".claude" / "we-state" / "workers"
        try:
            doc = json.loads((Path(folder) / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(doc, dict) or doc.get("session_id") not in (None, "", sid):
            return None  # an older worker's file under the same name
        live = [r for r in rows if _SESSION_ID.match(str(r.get("sessionId") or ""))]
        for field_, want in (("sessionId", "starter_session"), ("name", "starter")):
            for r in live:
                if doc.get(want) and r.get(field_) == doc[want]:
                    return str(r["sessionId"])
        return None

    def prompt_key(self, sid: str, what: str, hit: tuple | None, open_ep: dict | None) -> str:
        """``<sessionId>:<tool_use id>``; without a readable transcript the open episode's
        fallback key, else a new one from this sample."""
        if hit:
            return f"{sid}:{hit[0]}"
        if open_ep and open_ep.get("fallback") and open_ep.get("waiting") == what:
            return str(open_ep["key"])
        return f"{sid}:{what}:{int(self.now)}"

    def tmux_windows(self) -> dict[int, str]:
        """Pane pid → window name of the host's tmux server; empty without one (no error)."""
        out = self._exec(["tmux", "list-panes", "-a", "-F", "#{pane_pid}\t#{window_name}"], 10)
        if out is None:
            self.errors.pop()  # no tmux on this host is no failure
            return {}
        found = {}
        for line in out.stdout.splitlines() if out.returncode == 0 else []:
            pid, _, name = line.partition("\t")
            if pid.isdigit():
                found[int(pid)] = name
        return found

    @staticmethod
    def window_of(pid: Any, windows: dict[int, str]) -> str | None:
        """The window whose pane process is ``pid`` or one of its ancestors (``/proc``)."""
        if not isinstance(pid, int) or isinstance(pid, bool) or not windows:
            return None
        for _ in range(32):
            if pid in windows:
                return windows[pid]
            try:
                stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
                pid = int(stat.rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                return None
            if pid <= 1:
                return None
        return None

    def local(self) -> None:
        for command in self.local_checks:
            out = self._exec(["sh", "-c", os.path.expanduser(command)], 120)
            if out is None:
                continue
            if out.returncode != 0:
                self.errors.append(f"local check: exit {out.returncode}")
            for line in out.stdout.splitlines():
                text = " ".join(line.split())[:300]
                if not text:
                    continue
                kind = "disk" if text.split()[0].lower() == "disk" else "local_check"
                key = f"local:{kind}:{int(self.now)}:{event_id(text)}"
                self.new(key)
                # one fold object per command and kind: two checks never fold each other's lines
                self.emit(kind, key, f"{kind}:{event_id(command)}", iso(self.now), text=text)

    def error_event(self) -> None:
        if self.errors and self.now - self.st.get("error_ts", 0) >= HOUR:
            self.st["error_ts"] = self.now
            key = f"error:{int(self.now)}"
            self.emit(
                "poll_error",
                key,
                "poll_error",
                iso(self.now),
                count=len(self.errors),
                first=[name_of(e, 80) for e in self.errors[:3]],
            )

    def prune(self) -> None:
        for k in [k for k, v in self.seen.items() if self.now - v > KEEP_S]:
            del self.seen[k]
        for k in [k for k, v in self.jobs.items() if self.now - v.get("ts", 0) > KEEP_S]:
            del self.jobs[k]


def repo_ok(repo: Any) -> bool:
    return isinstance(repo, str) and bool(_REPO.match(repo))
