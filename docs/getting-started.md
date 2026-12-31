# Getting started

## Install

```text
/plugin marketplace add weside-ai/weside-crew
/plugin install we@weside-ai
```

Requirements: Claude Code (2.1.302 or later for the `/flow` pane), Git, Python 3.9 or later, and the `gh` CLI for PRs and GitHub Issues.

## Configure the repo

Run `/we:setup` in the repo. It detects the stack from marker files (`pyproject.toml`,
`package.json`, `Cargo.toml`, `go.mod`) and the ticketing tool (Jira through an MCP server, GitHub
Issues through `gh`, or none) and says what on GitHub keeps a crew from merging: auto-merge off, no
required check, merge commits off. It changes nothing there. Then it asks up to nine skippable questions: goals, ticketing, stack,
test discipline, verification, worker cap, how plans reach the default branch, time zone, and, where the `weside`
CLI (1.19.0 or later) is installed and logged in, the circle that shows this crew in the weside app. Picking a circle installs a small
background program (`weside crew service`) that keeps the board there up to date; skipping installs and
starts nothing. The answers go
to `.weside/config.json`. A re-run shows the
current value and asks before replacing it. When a crew works in the repo, setup also writes
`.weside/crew.json` (who is Product Owner, coordinator, HR, Tester, who owns which component) and a
stub role skill per member without one ([workflow.md](workflow.md#crew)). It asks once whether
several people work in the repo, each on their own machine; yes adds the `humans` block
([workflow.md](workflow.md#several-humans)).

Setup also offers the rule bridge for non-Claude agents (when the repo has `.claude/rules/`), the
shipped statusline (model, branch, PR, context, background sessions, cost) and the companion launcher `wclaude`
([companion.md](companion.md#a-companion-session)). It ends with a list of what this repo lacks and
what does not work without it.

The statusline can also feed claude-swap usage: [Statusline usage feed for claude-swap](#statusline-usage-feed-for-claude-swap).

## First story

1. `/we:epic` — describe the outcome. The skill writes the epic plan with its stories in
   `## Sequencing`. You approve the epic once; its stories need no further sign-off.
2. `/we:master <epic>` — the epic's master starts a refiner worker (`/we:plan-story`) that writes the
   story plan at `docs/plans/<KEY>-story.md`, then one `we:dev-medium` worker in its own worktree,
   checks the report against the acceptance criteria and the plan's verification, pushes once, opens the story's PR
   and runs `/we:ci-review` when CI concludes. A small story off every risk path takes the fast lane:
   no plan file, the criteria stand in the PR body.
3. `/flow <KEY>` — watch it: a pane with one light per step (plan, approval, build, PR, CI,
   review, merge), refreshed from git and GitHub. Its **Standup** button runs `/we:standup`.
4. Auto-merge is armed right after the PR opens, and GitHub merges once the branch's required checks
   are green. A diff in the computed one-way class, such as a money path, waits for your yes first
   ([who merges what](../we/skills/master/SKILL.md#close-the-run)). What holds a
   merge is the branch's required checks, so set them up before the first story: in a repo without any
   check your crew cannot merge, even after your yes.
5. `/we:merged` — removes the worktrees and branches and moves the ticket to In Review once the PR
   is linked. Done follows with the first release candidate that carries the story and passes; in a
   repo without release candidates `/we:merged` sets Done itself.

Which paths are risky is yours to say: `.weside/risk-paths`; `/we:setup` copies a template with the crew.
You approve every merge until a rules file is on the default branch.
The whole loop with its reasons: [workflow.md](workflow.md).

## Plugin settings

Every option, its default and the doc that explains it: [docs/README.md § Options](README.md#options).
[companion.md](companion.md) also shows how to start a session as one Companion
(`WESIDE_COMPANION=<Name> claude`).

## Statusline usage feed for claude-swap

If you rotate accounts with [claude-swap](https://github.com/realiti4/claude-swap), set
`WE_CSWAP_FEED_ACCOUNTS` (comma-separated cswap emails, e.g. in the `env` block of
`~/.claude/settings.json`) to spare cswap requests for those accounts. The statusline then records each
session's `rate_limits` per account in `~/.claude/.we-rate-limits.json` and, at most once a minute,
feeds the listed accounts to `cswap import-usage`, with the age of the reading. A reading older than
three minutes is not fed, and neither is one whose account is uncertain: a session that saw cswap switch
to another account feeds nothing until it restarts, and a reading from before the last switch is
dropped until its numbers change. Then cswap measures the account itself; a cswap version that cannot
measure a setup-token login shows no current usage for it in that time.
Dry run: `node ~/.claude/we-statusline.js --feed-cswap --dry-run`.
