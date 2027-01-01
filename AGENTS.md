# weside-crew — developer guide

Repository of the Claude Code plugin `we` (Agentic Product Ownership plus build pipeline) by
[weside.ai](https://weside.ai). User-facing overview: [README.md](README.md).

This is a public repository. Never commit internal weside architecture, API keys, internal URLs,
customer data or proprietary business logic.
Its commits, PR texts and PR comments are public too: they say how the thing behaves and what an
outside reader needs, never which gap or brake is behind it. Origin, quotes, names and internal
findings go to the ticket; the ticket key may stay.

## Binding contract

Every file under `we/` follows [we/AUTHORING.md](we/AUTHORING.md): what earns a line, the shape of a
skill, built-ins first, the measured facts a skill must respect.

## Layout

```text
.claude-plugin/marketplace.json   publisher weside-ai
we/                               plugin root
  .claude-plugin/plugin.json      name, version, userConfig
  .mcp.json                       weside-mcp (OAuth, optional)
  AUTHORING.md                    authoring contract
  process/                        the crew process: L0.md, L0-worker.md, humans.md (rendered by scripts/render_process.py)
  roles/<role>.md                 role cards (L1), rendered by scripts/render_process.py
  skills/<verb>/SKILL.md          one directory per /we:<verb>
  agents/                         dev-medium, dev-high, explore-medium, council-member (every agent seat of a council),
                                  lens-product, lens-architecture, lens-acceptance, lens-security (the lens panel)
  references/                     shared contracts, one owner per fact (.claude/rules/plugin-authoring.md § Single owner)
  types/index.d.ts                the hooks module's $.state contract (plugin.json `types`)
  docs/board.md                   the /board pane, board.json schema, moves, answers, staging
  templates/                      agents-skill/ (rule bridge for non-Claude agents), companion-skill/ (role-skill stub
                                  and pointer), orchestrate.md and risk-paths (copied by /we:setup), cold-reader.md
  hooks/
    hooks.json, register.ts       the hook table and the one function-hooks module (both panes)
    flow/, board/, plans/         the /flow pane (phase.ts; crewflow.tsx: its section Crew flow), the /board pane and its Zentrale pane (zentrale-pane.tsx, zentrale.ts; board.ts, work.ts, deliver.ts, probe.py,
                                  answer.py, deliveries.py, lease.ts (who delivers), limits.py), plan files and PRs both panes read
    SessionStart                  materialize_on_start, checkout_pull_on_start (ff-pull of the clean default-branch checkout),
                                  process_on_start (L0), role_on_start (role card),
                                  optimization_reminder, compact_on_start (matcher compact),
                                  events_on_start (the crew's event poller and this session's tail; what the
                                  session was started as, for the crew document)
    UserPromptSubmit              news_on_prompt (wake counter), sampler_on_prompt (dead sampler, blocked worker)
    PreToolUse                    worker_rights_gate (a process worker's rights and never-list), verification_gate (hint: PR body without a receipt),
                                  draft_reason_gate (hint: draft reason, ready on a conflict)
    Stop                          store_conversation_hook, conflict_gate (own DIRTY PRs, green PRs that lost their
                                  arm), reply_language_gate, question_gate, worker_report_gate (process workers), subagent_timing
    PreCompact                    epic_age_precompact (stale Updates Log)
    SubagentStop                  the dev-worker report gate (a hook on `we:dev-*`, no script)
    timing and telemetry          subagent_timing (SubagentStart/Stop, Stop, InstructionsLoaded, UserPromptExpansion, Skill)
    attention                     tmux_attention (window title white while the session waits, grey at rest)
  scripts/
    crew                          crew.py (the one reader of .weside/crew.json), crew_lookup.py (which crew a folder
                                  belongs to, the directory of main repos), crew_circle.py (that crew's weside circle,
                                  and its registration with the weside CLI's service),
                                  member_state.py (a member's state text and when it is stale),
                                  render_process.py, start.py,
                                  state_move.py, council_lens.py
    setup                         setup_check.py (what setup tells about the repo: default branch, GitHub settings,
                                  what is missing; read-only)
    board                         board.py, board_humans.py, board_staging.py, cold_reader.py,
                                  accept.py, ticket_adapter.py, epic_state.py, ticket_rest.py (the ticketing system over REST)
    gates                         ready_gate.py, plan_tier.py, risk_paths.py, risk_runner.py, lens_verdict.py,
                                  check-plan-identifiers.py, check-instruction-budget.py
    rules                         rule_loading.py, load-rules.py, probe-rule-loading.py, probe-hook-cap.py (fixtures/)
    sessions                      crew_view.py (the crew's read-only document: live sessions, work, waits, age),
                                  session_listing.py (the sessions of every claude-swap profile in one listing),
                                  session_refresh.py (roll-call of the live sessions' plugin versions, refresh plan),
                                  plugin_install.py (loaded and installed version, the compact handover)
    launch                        wclaude, we-worker, we-crew-collector (what the weside CLI's crew service starts:
                                  the installed plugin's crew_document.py loop), install_launcher.py, worker_launch.py, worker_rights.py,
                                  worker_supervisor.py (a worker's end and gc), worker_close.py (the one closing step after a
                                  merge), brake_replay.py (the gate's logged denials judged anew, offline), pin.sh, identity_cache.py,
                                  wake_poller.py, gh_anchor.sh
    watch                         watch-pr-checks.sh (CI to the merge), watch-pr-conflicts.sh, watch-worker.sh
    flow                          flow_log.py (the flow log's one owner), sampler_age.py, flow_report.py (the
                                  loop's numbers from gh and the board logs), flow_intervals.py (who works and who
                                  waits on whom: interval rows, the flow page and the efficiency section), context_load.py (what a cold
                                  start loads per role), command_center/ci_source.py (each PR head's CI queue and run, behind
                                  flow_report's gh cache)
    standup                       standup.py (the standup's one gather: portfolio, epic and story view, utilization,
                                  signals and the master → epic → stories → workers map, read-only)
    command centre                command_center/zentrale.py (the Zentrale's one document: with the owner, red,
                                  waiting, working, CI, accounts; fast and slow sources), open_ends.py (open ends and
                                  PR classes by arm_pr.sh's rule), ci_state.py (main verdict, workers, running
                                  checks, locks), accounts.py (cswap --store-only through an allowlist),
                                  gh_source.py (open PRs per repo through flow_report's gh cache),
                                  ticket_snapshot.py (the ticket snapshot's one atomic writer, whole or one ticket, and its reader)
                                  ticket_fetch.py (the scheduled snapshot: the ticket system's REST search into that writer)
                                  command_center/event_poller.py (the crew's one poller: GitHub, cluster,
                                  open prompts and local checks into events, routed by the `events:` block),
                                  event_sources.py (each event kind and its source), event_routes.py (the
                                  `events:` schema, the line text), event_tail.py (a session's delivery of its
                                  routed lines), epic_owner.py (the `epic_master` target: a PR's or red run's
                                  master session over board and ticket snapshot), push_notify.py (the
                                  poller's one webhook post to the human),
                                  crew_document.py (what one weside circle sees of this machine: the collector, one
                                  file per circle, nothing without one),
                                  crew_brief.py (the crew's brief as lines of that document, and which line is old),
                                  crew_answers.py (the owner's answers and load targets from weside: which entry is
                                  one, and its result; hooks/board/answer.py applies an answer),
                                  crew_terminal_answers.py (what companions entered in weside as the terminal shows
                                  it, its one filter, the owner's answer to a companion's question and what became of it),
                                  crew_wishes.py (a companion's wish to move a ticket: who may, the helper that moves it once),
                                  crew_commands.py (the owner's commands and messages from weside: the fixed table, one start at
                                  most over any crash, whom each one reached, the update's own process),
                                  load_target.py (the machine's load target: its one file, the measurement
                                  against it and the answer whether new work may start),
                                  weside_view.py (the Zentrale's rows, sessions and lanes from the file the
                                  weside carrier keeps, or why the machine's own are shown),
                                  transcript.py (a session's last tool call: the one a prompt waits on)
                                  command_center/crewd.py (we-crewd: the Zentrale as a read-only web page, bound
                                  to the host's own address, its port and the pane's probe), redaction.py (the one
                                  list of secret patterns: conversation hook and web view)
    PR and plan                   pr-body-receipt.py, plan_push.py (plans land by push), arm_pr.sh (arms
                                  auto-merge, never merges), required_checks.sh (a branch's required checks,
                                  read by arm_pr.sh and flow_report.py), review_unread.sh (hint: a quota left
                                  the head unread by Claude Review; arm_pr.sh, the watcher), test-delta.py,
                                  session_tokens.py, plan_archive.py (a closed epic's story plans into `_archive/`), retro_claim.sh, retro_write.py, optimization_close.py,
                                  pr_ready.sh (draft to ready and back with its `**Draft:**` line)
    statusline                    statusline.js, install_statusline.py
    hook state                    state_prune.py (ages out per-session hook files), claude_home.py (Claude Code's config dir),
                                  hook_compat.py (dual Claude Code and Antigravity hook I/O adapter)
    test support                  node_test_procs.py (the node binary and process reaping for statusline tests),
                                  slot_lock.py (the host's test slot: its one holder, the holder's note, who waits)
docs/                             user docs (index: docs/README.md)
tour/index.html                   one-page tour, served at plugin.weside.ai/tour/
tour/humans/index.html            tour page "Several humans, one crew", served at plugin.weside.ai/tour/humans/
scripts/                          repo checks: validate-frontmatter.py, validate-plugin-structure.sh,
                                  validate-consistency.py (also checks this layout names every file), full_test_run.py,
                                  check-version-bump.sh (no PR changes the version), release_version.sh (the version PR
                                  after a merge), vercmp.sh, check_compat_line.py, claude_review_gate.py,
                                  eval_summary.py (the committed table of an eval run),
                                  export_loop_svg.py (docs/loop.svg from the tour's drawing; run it after a change there)
evals/                            repeat cases for `claude plugin eval` (README.md), _scaffold/, results/<date>.md
```

## Conventions

- Every verb works without a weside account; Companion features are additive.
- Skills name ticketing actions generically ("move to In Review"), per `we/references/ticketing.md`.
- Tool commands are detected from the project's marker files, never hard-coded.
- No weside application paths, internal ticket keys or internal URLs in `we/`.
- A shared fact lives in one file under `we/references/`; skills point at it.
- A line says why, and a guideline where the case occurs comes before a rule or a check
  (`we/AUTHORING.md` § Guideline before rule).

## Checks before a commit

```bash
pre-commit run --all-files
python3 scripts/validate-frontmatter.py we/skills/*/SKILL.md we/agents/*.md
bash scripts/validate-plugin-structure.sh
python3 scripts/validate-consistency.py
python3 scripts/export_loop_svg.py --check   # docs/loop.svg against the tour's drawing
python3 scripts/full_test_run.py   # pytest we scripts under the host's test slot, prints its peak
python3 we/scripts/check-instruction-budget.py
claude plugin validate we && claude plugin test we   # the /flow and /board hooks module
```

A full local test run goes through `scripts/full_test_run.py`: on a host shared by several sessions it
waits for the test slot (`we/scripts/slot_lock.py`: `$WESIDE_TESTS_LOCK`, default `/tmp/weside-tests.lock`) and ends with its
peak process count and RSS; a single suite runs with plain `pytest <file>`. A worker on a shared
host whose test slot is taken runs only the suites its change touches with plain `pytest` and leaves
the full run to CI `Plugin Tests` (this repo's exception to the wait in `we/references/session-traps.md`
§ One heavy gate run; a single suite is no heavy run): the slot is shared with other repos' suites, and waiting on it
stalls the worker. The root `conftest.py`
turns the run red when a test writes the live brake log; such a test takes the `own_state_dir` fixture.

`claude plugin test` runs the `*.test.ts` files under `we/hooks/` against Claude Code's own
engine; CI runs it (job Hooks Module, a pinned CLI), and a change to the hooks module runs it
locally before the push too.
The module's types come from Claude Code: `claude plugin validate` prints what it hooks and calls.
The engine takes one `session.start` hook per module (`register.ts` starts both panes), follows
`$` past an import only into `function` declarations, and a pane's button that runs the plugin's
own command calls its function (`openFlow`, `openBoard`): `$.command.run` does not reach the
plugin's own hook.

Python floor 3.9 (macOS `/usr/bin/python3`): CI runs the tests on 3.9 and on the latest release.
Re-record `we/scripts/fixtures/rule-loading.json` with `probe-rule-loading.py` after a Claude Code
release that touches rule loading; a fixture the matcher disagrees with means the matcher is wrong.

## Versioning

`/plugin update` compares `version` in `we/.claude-plugin/plugin.json`; a push to `main` without a new
number stays invisible to users. No PR changes `version`, so open PRs never collide there: the required
`Version Bump Check` refuses it. The session that starts the plugin update (`claude plugins update
we@weside-ai`) first runs `scripts/release_version.sh`, which opens a PR with only that line, runs it
again once that PR is green (later commits may ask for a higher number) and merges the PR. The number
comes from the commits: patch, minor for `feat`, major for `type!:` or a `BREAKING CHANGE:` footer, so
a removed or renamed verb is marked as breaking in its commit.

## Plugin and weside backend

The plugin reaches the weside backend only through the `weside-mcp` server. One exception, for a repo that
names a circle: the plugin writes the crew document to a local file and the `weside` CLI carries it
out and weside's board and the owner's answers back in (`we/docs/board.md` § The crew in weside); the plugin itself calls no
weside address and holds no token. A change to an MCP tool
signature needs both the backend implementation and the skills that call the tool updated.
