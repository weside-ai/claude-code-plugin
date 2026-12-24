# Workflow

## The whole loop

[![The loop on three levels: direction, coordination, operation](loop.svg)](https://plugin.weside.ai/tour/#loop)

The [tour](https://plugin.weside.ai/tour/#loop) walks through this drawing stop by stop. The path of
one story, with its loops back:

```mermaid
flowchart TD
    A("Backlog<br/>story of an approved epic") --> K{"small and off<br/>every risk path?"}
    K -- "yes: fast lane" --> B
    K -- "no" --> P["refiner worker<br/>/we:plan-story"]
    P --> R{"Ready gate<br/>on T2 also three lenses"}
    R -. "red" .-> P
    R -- "green: Selected" --> B["build worker, own worktree<br/>/we:develop"]
    B --> L["master checks the report,<br/>pushes once, opens the PR"]
    L -. "criterion without evidence" .-> B
    L --> C{"risk class<br/>of the diff"}
    C -- "T0, T2: auto-merge armed" --> G["GitHub: required checks<br/>findings: /we:ci-review"]
    C -- "one-way: your yes<br/>on the board" --> G
    G --> M["merged<br/>/we:merged: In Review"]
    M --> RC["release candidate<br/>receipts on staging"]
    RC -- "green: /we:accept" --> D("Done")
    RC -. "red: fix story in the same epic" .-> A
    D --> X{{"prod, on your word"}}
    D -. "last story of the line" .-> F{{"good as is?"}}
    M -. "friction" .-> O["/we:retro → inbox → /we:optimize"]
```

## Plan: epics and stories

| Unit | Artifact | Verb |
|---|---|---|
| Goal file | goals with metrics, no epics | — (you and the escalation owner) |
| Epic | one outcome, `serves: <metric>`, at `docs/plans/<epic>-epic.md` | `/we:epic` |
| Story | one PR, build-ready plan at `docs/plans/<KEY>-story.md` | `/we:plan-story` (a refiner worker) |

`/we:epic` writes or sharpens an epic and shows status by default; an epic too big for one outcome
becomes linked epics. Approval is per epic: a story plan that passes the Ready gate is Selected
without a per-story sign-off. `/we:council` convenes role lenses on any question; `/we:grill`
stress-tests any plan one question at a time. Epic frontmatter, finish line and upkeep:
[we/references/epic-plan.md](../we/references/epic-plan.md).

**Fast lane.** Small work off every risk path needs no plan file, no refiner and no panel: the master
pulls the ticket, a worker builds it, and the acceptance criteria stand in the PR body. The full
path is for work on a risk path and for stories that need a design first.

**Ready gate.** A story is Selected once its plan is on the default branch and `ready_gate.py` is green. Every
acceptance criterion names how it will be proven: a `receipt` (a script that runs on staging), `ci` (a
running test) or a `walk` (a person's path through the screen).

## Risk: what a change may do on its own

A script (`risk_paths.py`) compares the paths of a diff with `.weside/risk-paths`; nobody grades a change by hand.

| Class | What it is | Before the build | Merge |
|---|---|---|---|
| T0 | everyday work | Ready gate (fast lane: none) | by itself, once the required checks are green |
| T2 | a path your repo lists as risky | Ready gate and three lenses on the plan; the lenses read the diff again | the same |
| T2 one-way | computed amounts, a destructive migration, Terraform or secrets, the brake's own code (classifier, gates, review workflows, crew file) | as T2 | on your yes: the session asks on the board, then arms |

Lens verdicts are input for the owner. What holds a merge is the repo's required checks.

## Build: one master per epic, one PR per repo and package

`/we:master` is the epic's master. It reads each story's state from git, starts a refiner worker
(`/we:plan-story`) for a story without a plan, and a dev worker (`/we:develop`) for a Selected
story. The worker implements the phases in its own worktree, runs the local gates, commits
and reports; it opens no PR and runs no CI. Local review is deterministic (hooks, the affected
tests); the only local LLM review is one `code-review` at `high` for money, auth, tenant isolation
or a migration, because CI runs the Claude and Codex reviews on the PR. The Lead checks the report,
merges the base, pushes once, opens the story's PR (`/we:pr` does the same by hand) and runs
`/we:ci-review` after CI concludes, up to three rounds.

The dispatch contract: [we/references/worker-dispatch.md](../we/references/worker-dispatch.md).
With a crew, its `launch.worker` is the command that starts each worker
as a session of its own (§ *Worker launch backend* there); a subagent reads and reviews, never
builds. Without a crew a worker may run as a subagent, which bills the Lead's account.

## Crew

With a crew (`/we:setup` § Crew writes `.weside/crew.json`), the build above runs inside the crew
process: you approve epics; a Product Owner orders them; a coordinator starts one master per epic in
progress (a session that runs `/we:master`) and carries what goes to you through the board
(`/board`); component owners judge the HOW; a Tester owns acceptance and prod, and `/we:accept` sets Done from the
receipts of a release candidate.
Every session loads the crew process at start (`we/process/L0.md`) and its role card
(`we/roles/`). The crew file: [we/references/companion-session.md](../we/references/companion-session.md) § Crew.

### Several humans

Several people can work on one project, each running `wclaude --start` with their own crew sessions
on their own machine; the machines share only the repo, the ticketing system and chat. The crew file
names them under `humans` (schema: `we/scripts/crew.py` § Humans; `/we:setup` § Crew asks for them,
[we/skills/setup/references/humans.md](../we/skills/setup/references/humans.md)):

```json
"humans": {
  "alice": {"name": "Alice", "email": "alice@example.com", "decides": ["money", "prod"],
            "owns_states": ["selected", "in_progress", "in_review", "done"],
            "runs": ["coordinator", "architecture", "acceptance", "masters"]},
  "bob":   {"name": "Bob", "email": "bob@example.com", "decides": ["product direction"],
            "owns_states": ["on_hold", "backlog"], "runs": ["product"],
            "companions": {"product": "Paula"}}
},
"board": {"ticketing": "jira", "jql_scope": "project = PROJ",
          "signals": [{"state": "selected", "role": "coordinator", "jql_window": "35m"}]}
```

- `wclaude --start` finds who you are (`WE_HUMAN`, else `git config user.email`) and starts the
  coordinator if you run it, else your first role, and opens the product owner in a second tmux
  window if you run that; `/we:start` offers the rest of your `runs`, default no. `--role <key>`
  starts one more of your roles. Each session gets `WE_HUMAN`, `WE_ROLE_ID` (the role key) and
  `WESIDE_COMPANION` (your name for it).
- A state may have several owning humans (`owns_states`); only an owner moves a story on from it,
  and a state nobody owns, anyone moves. Out of a running state (In Progress and later) a
  non-owner asks the owner instead (`board.py ask --to <owner>`). Every move reads the ticket's
  status first: each machine keeps its own log, the ticket is the one state all share.
- The product role moves a story to Selected only with `board.py select`, once the plan is on the
  default branch and the Ready gate is green (on a T2 plan the three lenses too); that move is the coordinator's start signal, which
  `board.py signals` puts on its board.
- Across machines, a question is a ticket comment plus a label (`board.py ask --to <human>`). The
  asked human sees it with `board.py inbox` and answers with `board.py reply`; only that human's
  accounts answer it, and the reply comes back to the asker's board. The asker withdraws or
  supersedes its own question (`withdraw`, `supersede`). A claim is a ticket comment
  (`board.py claim`); chat only wakes someone.
- An In Test step exists only where the crew maps it (`board.states.in_test`); with an owner of
  In Test, Done comes only from In Test.
- Verbs and refusals: [we/docs/board.md](../we/docs/board.md) § Several humans. A walk through one
  day: [the tour page](https://plugin.weside.ai/tour/humans/).

## The effort rule

- The default worker is `we:dev-medium` (Opus, effort `medium`).
- `we:dev-high` for a promise that must hold across several code paths, for transactions, money or
  idempotency, for auth or tenant isolation, for a fix routing around a fragile path, for a second attempt after a failed worker,
  and for plan-writing. The Lead names the reason in the dispatch.
- A master may start a normal chunk on Sonnet and keeps Opus for a demanding one, the reasons above.
  Haiku only for chunks it names mechanical. Masters, companions and lens agents run on Opus.
- One implementer per story. Parallel workers only for disjoint files with a contract that already
  exists on the base branch.

The measurements behind these rules: [we/AUTHORING.md](../we/AUTHORING.md), section *Measured facts
a skill must respect*.

## Watch: `/flow` and `/board`

`/flow <KEY>` maps each story onto seven lights: Plan, Approval, Build, PR, CI, Review, Merge. It
reads git and `gh` on its own every two minutes, so it shows the same state whether the Lead, a
worker or you moved the story. Its buttons start the verb the state calls for. Details:
[flow.md](flow.md).

`/board` is the inbox of the person at this machine. Each question comes with a recommendation and
**Accept** (**Go** on a one-way merge), **Deny**, **Follow-up** and **Update**; the answer goes to
the session that asked. Its **Zentrale** button opens the command centre: what waits for you, what
is red, what waits, who works, CI and accounts. Details: [we/docs/board.md](../we/docs/board.md).

## Deliver: from merge to prod

1. **Merge.** Auto-merge is armed with `arm_pr.sh <PR>` right after the PR opens, for the one-way class after
   your yes; the repo's required checks hold it. `/we:merged` removes worktrees, branches and
   processes and moves each landed story to In Review: merged, release candidate pending. A red default
   branch stops no merge; one fix PR answers it, and only prod waits.
2. **Release candidate.** A scheduled job of your repo cuts it from the default branch and puts it on staging. The
   receipts of the stories it carries run there.
3. **Done.** `/we:accept` reads the verdict: green stories go to Done with a generated comment that
   names what is not proven, red findings go to their owner. Walks through the screens follow per
   release candidate. A repo without release candidates sets Done at `/we:merged`.
4. **Prod.** An accepted candidate's commit ships, only on your word.
5. **Finish line.** When the last story of the epic's line is Done, the master asks "good as is?" with
   three to five things to try. Nothing more is built on the epic until you answer.

## Learn

`/we:retro` turns the frictions of a cycle into inbox entries. `/we:optimize` decides them on
evidence, applies the approved ones and gives each a review date; what did not help is taken out again.
