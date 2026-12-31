---
name: accept
description: >
  Carries a receipts job's verdict onto the board: green stories to Done with their generated comment,
  walks queued, red findings routed. Triggers: "/we:accept [run-id]", "accept the RC".
needs: [ticketing]
---

# /we:accept

The receipts job of a release candidate decides; this skill carries. It reads one run's verdict
(`accept.json` in its artifact), moves each green story to Done, queues the walks and routes the red
findings. You judge nothing here: a verdict you disagree with is a finding for the job's owner, not
a hand move. When a story is Done: L0 § Lifecycle. Format and files: `${CLAUDE_PLUGIN_ROOT}/docs/board.md` § Acceptance.

## 1 · Run (the acceptance role, after each RC's receipts job)

Before the run, read the plan of each story In Review for an operator step (a step a person runs
by hand outside the merge: a backfill, a seed, a setting) and judge it per environment:

- a staging step, or any step due by Done: its done mark in the plan, or the story is held;
- a prod step the plan schedules after Done: its dated row in the repo's open-items list, or the
  story is held.

A held story goes in as `--hold <KEY>="operator step <step> (<env>) not marked"`: it stays In
Review with a `hold:` line, and the next run of the RC without the hold moves it.

- Bad: the backfill never ran on staging, the receipts were green, the story went Done.
- Good: `--hold AB-12="operator step backfill (staging) not marked"`, the master gets the line.

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/accept.py run --run-id <run-id> [--hold <KEY>=<reason>]...
```

- Pass the run id of the RC's receipts run, never a file: the script checks the run's provenance
  (the repo's `acceptance.receipts_workflow`, a `push` of a tag matching `acceptance.rc_tag_glob`,
  the tag's commit on origin's default branch, the verdict naming that RC and run) and downloads the artifact
  itself.
- `refused: run <id> …` or `verdict expired, rerun receipts on the RC`: report the line to the
  machinery owner and stop. Never work around it: no downloaded file, no hand-made verdict.
- Exit 1 with `board.py move <KEY> done: refused: …` lines: those entries stayed In Review; the
  others ran. Report each refused key with its line.

## 2 · Carry what it printed

- `carry: [...]` (last line, ticketing `jira`): execute every op in order with the ticketing MCP
  (each `transition`, then its `comment`), then re-read each ticket's status. A failed op: report
  it; `board.py check` shows the gap later.
- `route: <member> <KEY> <check> FAIL — <reason>`: send the line to that member (`SendMessage` to
  their session) as a finding on the story; it stays In Review.
- `hold: <KEY> <reason>`: the job could not judge the story; send it to the story's master. With
  `PR #<n> not in <rc>` nobody acts: the next candidate closes it.
- `sample: <KEY> → <keeper>`: the board holds a `sample` item; the keeper checks that story post hoc.

## 3 · Walk the queue

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/accept.py queue
```

One line per open walk: `<KEY> AC<n> <persona> · <screen> (rc <rc>)`. Start one acceptance worker
per RC with `worker_launch.py launch --utility --agent we:dev-medium --model sonnet` and a read-only brief (`references/worker-dispatch.md`
§ Card worker); its brief file carries the acceptance card and lists
that RC's queue lines with persona and screen. A check that only reads the database needs no worker: run it yourself.
A walk holds no Done: its comment names what it observed and carries a `Not proven: <what>` line;
a finding becomes a fix ticket in the story's epic (L0 § Release), no exception for money, auth or tenant. Close each walk with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/accept.py walked <KEY> --comment-file <comment.md>`.
A story with no built commit in any RC range, accepted by its walk alone, closes with
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/board.py move <KEY> done --walk-only <comment.md>` (the row keeps the walk as evidence).
Right after `walked`, write the outcome of each card line § 5 left waiting on that walk (`yes` when it raised a fix ticket, else `no`).

## 4 · Finish lines

For each epic whose story moved to Done in this run and whose plan has `line:`, run
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/epic_state.py line <epic plan>`. On `finish line reached`, send
`finish line reached · <EPIC> · <line_goal>` to the epic's master (no master: the coordinator); the
master closes it per `references/epic-plan.md` § Finish line (leftovers first, then "good as is?").

For each key moved to Done, `rg -l "depends_on: .*<KEY>" docs/plans/` on the default branch names
the stories that waited on it: send `<KEY> Done · <dependent KEY> may start` to the master whose
board line carries the dependent key (no master: the coordinator), so the promise needs no one's
memory.

## 5 · Card outcomes

Carry the verdict into `brakes.jsonl` too: each `card` line (`worker_rights.py brake card`) with
`PASS`, no `outcome` line for its `pr`, and a PR whose merge commit the RC contains gets one line,
`route:` on its story or a fix ticket from its walk → `danger yes`, Done with no finding →
`danger no`, a story still walking waits for `walked` (§ 3):
`python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worker_rights.py brake outcome --pr <N> --kind card --danger yes|no`.

## Done when

- [ ] every `done` entry has its row in `board-transitions.jsonl` and its `carry:` ops executed
- [ ] every story whose operator step lacks its mark for its environment went in as `--hold`
- [ ] every `route:` and `hold:` line reached its member (a `PR #<n> not in <rc>` needs none)
- [ ] every epic whose line this run completed is reported to its master
- [ ] every story whose `depends_on` names a key moved to Done is reported to its master
- [ ] every RC with an open walk has its worker (a pure database check: you ran it), or is named in your report with why it waits
- [ ] every unjudged `PASS` card line of a PR in this RC has its outcome, or waits on a named walk
