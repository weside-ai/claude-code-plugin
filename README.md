# we — Agentic Product Ownership for Claude Code

[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE) · [Take the tour](https://plugin.weside.ai/tour/) · [Docs](docs/README.md)

You decide what gets built and why. `we` turns that into merged, accepted pull requests: Claude Code
sessions plan the work, build it and check it, and they ask you only what needs a person.

[![The loop: a goal becomes an epic you approve; a master pulls its stories through plan, build and pull request; a release candidate proves them; prod ships on your word](docs/loop.svg)](https://plugin.weside.ai/tour/#loop)

- **You approve an epic once.** It is one outcome that serves a metric of your goals, cut into a few
  stories. No story needs your sign-off after that.
- **An epic master builds it.** One session per epic starts a worker per story, one pull request per
  repo and package, and clears CI and review findings until green.
- **Risk decides the path.** Small work takes the fast lane without a plan file. Work on a risk path
  is read by three fresh lenses. What cannot be undone waits for your yes.
- **Merged is not done.** A story is Done once a release candidate carries it and its checks passed.
  Prod ships on your word.

It works alone in one session, with a crew of sessions that each guard one area, and with several people on
their own machines. It works with Jira, GitHub Issues or no tracker, and needs no account;
the board moves Jira tickets, not GitHub Issues.

## Install

```text
/plugin marketplace add weside-ai/weside-crew
/plugin install we@weside-ai
/we:setup
```

`/we:setup` runs once per repo. It detects stack and ticketing, asks up to nine skippable questions
and writes `.weside/config.json`. Then `/we:epic` shapes your first epic and `/we:master <epic>`
builds it. Step by step: [docs/getting-started.md](docs/getting-started.md).

Requirements: Claude Code (2.1.302 or later for the panes), Git, Python 3.9 or later (macOS: the one
from the Xcode Command Line Tools is enough) and the `gh` CLI for PRs and GitHub Issues.

## What you decide, what runs on its own

| Yours | The crew's |
|---|---|
| goals and their metrics | story plans, checked by a script before code |
| each epic and its finish line | building, tests, pull requests |
| merges of the one-way class: money, destructive migrations, Terraform and secrets, the crew's own safety rules | every other merge, once the repo's required checks are green |
| "good as is?" when the last story is done | red builds, review findings, clean-up |
| prod | the proof on a release candidate, and the note of what is not proven |

A session arms auto-merge right after it opens a PR; GitHub holds the merge until the required
checks pass. A one-way PR is asked on the board first and armed only after your yes. Who merges what:
[`/we:master` § Close the run](we/skills/master/SKILL.md#close-the-run). These rules are instructions
and permission prompts, not a boundary: what holds against outsiders is your repository's ruleset
(required checks, code owners) and how you handle secrets.

## Verbs

**Decide**

- `/we:epic` — status of an epic, or shape or create one.
- `/we:council` — three to five seats and a skeptic each write a page alone, only a real disagreement is exchanged, one named person decides.
- `/we:grill` — one question at a time until every branch of a plan is resolved.
- `/board` — a pane with everything that waits for you, each question with a recommendation and buttons, and which session works on what. [we/docs/board.md](we/docs/board.md)

**Build**

- `/we:master` — runs an epic: a refiner worker where a plan is missing, a build worker where one exists, one PR per repo and package.
- `/we:plan-story` — writes a build-ready story plan with no user in the room; what a refiner worker runs.
- `/we:develop` — implements one chunk in its own worktree, runs the local gates, commits, reports.
- `/we:lens` — fresh lens agents (product, architecture, acceptance, and security where the crew defines it) judge a plan or a PR diff in parallel.
- `/we:pr` — opens the PR with evidence per acceptance criterion and the net test delta.
- `/we:ci-review` — collects every CI and review finding, fixes by severity, resolves threads, pushes once.
- `/we:merged` — after the merge: removes worktrees and branches, moves the story to In Review.
- `/we:accept` — carries a release candidate's receipts onto the tickets: green stories to Done with a generated comment, red findings to their owner.

**Watch and pick up**

- `/flow` — a pane with a traffic light per pipeline step for a story, an epic or this session's work; its buttons run the next verb. [docs/flow.md](docs/flow.md)
- `/we:standup` — what we work on, where it stands, what you must do next; read-only.
- `/we:resume` — picks open work, workers and CI watches up after a usage-limit stop.
- `/we:sideload` — works in a neighbour repo from here.

**Get better**

- `/we:retro` — turns the frictions of a session or PR cycle into proposals in an inbox.
- `/we:optimize` — decides those proposals on evidence, applies the approved ones, keeps a ledger with review dates.
- `/we:instruction-audit` — checks rules, skills and AGENTS.md against current Anthropic docs and a budget.
- `/we:harness-review` — measures the crew's last 14 days, asks each role its top friction and writes one ranked plan.

**Set up**

- `/we:setup` — per-repo configuration, council roster, the crew and its humans, rule bridge, statusline, launchers.
- `/we:start` — the start check that `wclaude --start` opens: who you are, which role, which sessions of the crew to start. [docs/companion.md](docs/companion.md)
- `/we:pin` — which account pays for this master session, and switching it. [docs/companion.md](docs/companion.md)
- `/we:materialize` — loads your weside Companion's identity (needs a weside.ai account).

## A crew, and several people

`/we:setup` can write a crew into the repo (`.weside/crew.json`): who owns product, architecture,
acceptance, CI and operations, and coordination. A person or a companion can hold each role. Every session then starts
with the same short process and its role card. Several people can share one crew, each with their own
sessions on their own machine; the ticket carries claims, questions and answers between them.
[docs/workflow.md § Crew](docs/workflow.md#crew) · tour page
[Several humans, one crew](https://plugin.weside.ai/tour/humans/)

## Optional: weside Companion

With a [weside.ai](https://weside.ai) account a role can be one of your Companions, with its own name
and memory: council seats carry their identities, and turns can be stored as their memories. Every other
verb works without an account. [docs/companion.md](docs/companion.md)

## Links

- [Agentic Product Ownership](https://www.leadingcompanions.ai/agentic-product-ownership): the concept
- [Agentic Company](https://www.leadingcompanions.ai/agentic-company): how we work this way ourselves, with numbers
- [Issues](https://github.com/weside-ai/weside-crew/issues)
- [AGENTS.md](AGENTS.md) — developer guide for this repo
