# The board pane: `/board`

`/board` opens a pane beside the transcript with the workspace board: what waits for the owner (you),
which sessions run, who leads them and what each works on. An orchestrator session keeps the board
in one JSON file; the pane reads it and adds what it sees live of each running session. The pane
never writes the file; the owner answers a question or marks a news item read with a button, which
appends to a file of its own.

```text
◆ Board  as of 12 min ago (Orchestrator)
████████░░░░  2/3 masters active · 2 waiting for you
1 in CI
Finish what is open → money → marketing.

╭──────────────────────────────────────────────────────────╮
│ News (2)                                                 │
│ [ Read ] ⚑ v2.4.1 is tagged, prod still reports          │
│            v2.4.0  today                                 │
│            The rollout hung on a GitHub 502 and was      │
│            restarted; the lead re-tests once it is live. │
│ [ Read ] ◉ Sign the processor agreement in the           │
│            billing dashboard before Friday so the …  2 d │
╰──────────────────────────────────────────────────────────╯
[ ▸ Log (3) ]

[ ▸ Notes ]  older free text, folded to its first line

╭──────────────────────────────────────────────────────────╮
│ Waiting for you (2)                                      │
│                                                          │
│ Q2  9 d  marketing  PROJ-41                              │
│ Storyline S1–S3                                          │
│ [ Deny ] [ Follow-up ] [ Update ]                        │
│                                                          │
│ Q1  today  lead  PROJ-40                                 │
│ Live test AC 16                                          │
│ → tonight                                                │
│ [ Accept ] [ Deny ] [ Follow-up ] [ Update ]             │
│ ✓ accepted 18:12 UTC (Orchestrator)                      │
╰──────────────────────────────────────────────────────────╯

╭──────────────────────────────────────────────────────────╮
│ ◉ lead  [Lead]  PROJ-40  waiting  ● bypass  [ ▸ Work ]   │
│ Handoff                                                  │
│ waits for the live test                                  │
│ P2 · test live                                           │
╰──────────────────────────────────────────────────────────╯
╭──────────────────────────────────────────────────────────╮
│ ● CTA  PROJ-55  idle  ● bypass  P3  [ ▾ Work ]           │
│ Bugs                                                     │
│ three workers                                            │
│ Saga Reliability (active)                                │
│   Epic PROJ-55 Bug sweep (selected) · 1/4 stories merged │
│     ● PROJ-57 Chip state per plan  CI                    │
│     ● PROJ-58 Retry on 502  build                        │
│     ● PROJ-59 Cancel twice  approved                     │
│                                                          │
│ └ ● chip  PROJ-57  #5560  busy  ●  CI running            │
╰──────────────────────────────────────────────────────────╯

[ + 2 idle/other ]

[ Refresh ]  [ Command centre ]
file 18:10 UTC · live 18:10 UTC · watch 3 s, all 1 min
● runs  ◉ waits for you  ○ rests  ? unknown
second ● = start mode
```

## Layout

From the top: the header with the board's age and a counter (a bar of the masters by lamp, how many
are active, how many questions wait for you, how many sessions are in CI; with a load line, § Limits,
only the questions and CI), the `priorities` line, the
unread `news` in one frame with the folded **▸ Log** under it (§ News) and, when set, the older `notes` folded to one line. Then one frame with the open questions, oldest first (only they count as waiting), and one frame per
master with its workers inside, each worker on one line cut to the pane. A master whose group neither
runs nor waits (`idle` or `done`, workers too) and a headless worker group at rest fold into the
last line, **+ N idle/other** (with `(k stale)` when k of them are stale), which opens and closes
them; every session running but not on the board is named in a warning line under it. The frame's border takes the master's lamp colour, red when its start mode is red. The frames
sort by that colour: yellow (waits) first, then green (runs), red, and grey (rests or unknown); a red
frame that waits counts as yellow, and within one colour `priority` orders them. The pane
breaks a header line between its parts, never inside a frame, so it stays readable at 60 columns.

## News

`news` is a list of short items for the owner: what happened that the owner wants to know (an RC cut,
prod live, an epic done), what blocks (`gate`) and what the owner must do (`todo`). The coordinator
writes one with `board.py news add --title "<one line>" [--body "<detail>"] [--kind info|gate|todo]`
(at the top, id `N<n>`), the machinery writes `todo` items itself (bundle, staging past its SLA,
signals, and the launcher's supervisor with `board.py news worker --id W-… --title T`: a worker's
stop its starter could not be told, a permission prompt older than 15 minutes; once per id). The
event poller writes a `gate` item the same way (`--kind gate`) for a damage event no running session
received (§ Event lines).

```json
"news": [
  { "id": "N3", "kind": "gate", "title": "v2.4.1 is tagged, prod still reports v2.4.0",
    "body": "The rollout hung on a GitHub 502 and was restarted; the lead re-tests once it is live.",
    "ts": "2026-10-30T20:40:00+01:00" },
  { "id": "N2", "kind": "todo", "title": "Sign the processor agreement before Friday", "ts": "2026-10-28" },
  { "id": "N1", "title": "Kernel runs on its own until the money stories merged" }
]
```

| Field | Meaning |
|---|---|
| `id` | required, unique across `news` and `owner_queue` (both answer into one file); a changed message takes a new id |
| `title` | required, one line, bold; the pane breaks it onto a second line and cuts it at the end of that |
| `body` | optional detail, dimmed and indented under the title; keep it to a few lines |
| `ts` | optional date or ISO timestamp; shown as its age (`today`, `2 d`) |
| `kind` | optional: `info` (`•`, the default), `gate` (`⚑`, something blocks), `todo` (`◉`, the owner must act); another kind draws as `info`, except those below |

The list keeps the file's order, so the orchestrator puts the newest or most urgent first. Each item
carries **Read** in front; a press appends a `read` line to the answers file (§ Answers) and the item
leaves the pane at once; `board.py` drops it from `news` on its next write (§ Pruning). Until then
an item whose newest line is `read` stays hidden. With every item read the frame is gone.

**Not for the owner.** What a session keeps for the record stays out of the frame. Under it,
**▸ Log (n)** folds the board's `log` (newest first, twenty lines when open, no buttons): a
`decision` (§ Questions and decisions), a `sample` (§ Acceptance), an `escalation` item (the role
holder's signal, § Escalations; the owner's stage is a `todo`, which stands in the frame), and an
older `news` item without an `id`. `board.py` writes decisions and samples to `log` itself, and every write
moves such items, and any `news` item without an `id`, from `news` into `log`, keeping the newest 50
(`tidy_news`, `LOG_KEEP`). A question the cold reader returned (`returned to <asker>: …`) is its
asker's: the refusal and the line's `note` carry it, the owner's news never; an older `returned` item
shows nowhere and goes on the next write (§ Pruning).

`notes` as one string works too: it folds to **▸ Notes** and its first line, dimmed,
and opens to the whole text on a press. A new board writes `news`.

## Work

A master whose group carries ticket keys (its own `keys` and its workers') or a `work` tree has a
toggle last in its title: **▸ Work** closed, **▾ Work** open. Every box starts closed; the pane
remembers per master which are open, across refreshes and restarts. Open, the box shows a compact
tree of the work in progress:

```text
Saga <title> (status)
  Epic <KEY> <title> (status) · n/m stories merged
    ● <STORY-KEY> <title>  <phase>
PROJ-99 (no plan)
```

The tree grows from the keys, read like `/flow` reads them: the plan files `docs/plans/*-saga.md`,
`*-epic.md` and `*-story.md` on the default branch of the repo the master runs in (`cwd`), linked by
their frontmatter (`story`, `epic`, `saga`, `ticket`, `status`, the first heading), and the stories'
PRs from `gh`. A key that is an epic brings the epic with all its stories; a story brings its epic, or
stands alone without one; an epic with a `saga` sits under it. A key without a plan file is a leaf
`<KEY> (no plan)`. The lamp is the story's `/flow` phase: `plan`, `approved`, `build`, `PR`, `CI`,
`CI red`, `PR closed`. Merged stories only count in their epic's line. The group's own stories lead
their epic, then the most urgent; at most eight story lines, the rest as `+ k more`.

Nothing is read while a box is closed. Opening one derives its tree; once open, the trees refresh
every two minutes like `/flow`, with one `git fetch` per repo for all its open boxes; **Refresh**
fetches again. A master without `cwd` says so in its box.

A session's `work` field is a ready tree that replaces the derived one, for a repo without plan
files. It needs no `cwd` and nothing is fetched for it:

```json
"work": [
  { "kind": "saga", "title": "Brand refresh", "status": "active", "children": [
    { "kind": "epic", "key": "LC-12", "title": "Launch kit", "status": "selected", "children": [
      { "kind": "story", "key": "LC-13", "title": "Press page", "phase": "dev" },
      { "kind": "story", "key": "LC-14", "title": "Logo files", "phase": "merged" },
      { "kind": "story", "key": "LC-15", "title": "Fact sheet", "status": "drafting" }
    ] }
  ] }
]
```

| Field | Meaning |
|---|---|
| `kind` | `saga`, `epic`, `story`, or `key` (a leaf without a plan) |
| `key`, `title`, `status` | shown as written; a story's `status` stands where the lamp would without a `phase` |
| `phase` | a story's lamp, one of `/flow`'s phases: `idea`, `draft`, `refined`, `dev`, `ci`, `ci-red`, `ready`, `merged`, `closed` |
| `children` | a saga's epics, an epic's stories |

## Refresh

**Refresh** (hotkey `r`) re-reads the board file, the answers file, the ledger and the live column, and
derives every open work tree with a fresh fetch. It also asks the coordinator to rebuild the board: one
line `{"id": "rebuild", "answer": "rebuild", ts, session}` in the answers file, which the deliverer
carries like an answer (§ Delivery): by prompt into the coordinator's session (at once when the pane
runs there), with its ledger row, resubmit and refusal; its text is the board's
`answer_prompts.rebuild`, else the default in `board.ts`. A press writes no line while an earlier
request is still owed (newer than the ledger's epoch, no verdict on its coordinator row): a busy or
stopped coordinator gets one request, not one per press, and a stored or refused one lets the next
press ask again. Before the deliverer's first start requests stay ten minutes apart (`rebuildWaits`,
`REBUILD_MS` in `deliver.ts`). Without a coordinator a press writes none. Opening the pane re-reads without asking.

## Opening it

`/board` opens the pane with the Flow pane (`/flow`) as its neighbour tab, the Board in front; the
flow pane's **Board** button does the same. The Flow pane shows first its section **Crew flow** (who works, who waits on whom since when, CI
queue and run per open PR, stories waiting on acceptance, every gap, and the swimlane page's path),
read from the last snapshot of `scripts/flow_intervals.py --snapshot` with its age shown; a snapshot
older than 5 min starts one refresh in the background. Below it come the story lights for what this
session works on, when the session names a key. The board's **Command centre** button opens the
command centre in six sections: **With the owner**, **Red**, **Waiting**, **Working**, **CI** and
**Accounts**. In a repo that names a weside circle its head says whether rows and lanes come from
weside or from this machine, and why (§ The crew in weside; `weside_view.py`). weside's strips also show the times nothing is known of, as `?`, where an empty cell says that nobody
ran; an ongoing one is judged from the crew document and the carrier's `read_at`, not from the board's
`heard_at` in the file, which is as old as its last new log row. It renders
`scripts/command_center/zentrale.py --json`; that script's docstring owns
what each section holds, its sources, thresholds and `schema_version`, and `open_ends.py` owns the
row contract: a pull request is always with the session that leads it, never with the owner, whose
part is the merge question. **Swimlanes** draws `scripts/flow_intervals.py --json` as one lane per session (keys
`1` and `2`: 8 h and 24 h); **Sections** returns. Below the title the pane names the web view: the
link from the crew's `zentrale.web_url` (none while it is unset) and whether `we-crewd` answers on
this host (`scripts/command_center/crewd.py probe`). `we-crewd` serves the same document and the
flow page read-only, for a browser or a phone behind the network's own gate; its docstring owns the
bind rule, the field allowlist, the redaction and the headers, and a launcher of the host starts it
with `crewd.py serve --bind "$(crewd.py host-ip)"`. The server
ends with code 0 once the installed plugin changes; the launcher starts it again after every end, not
only after a failure. Until `/board` runs in a session the pane polls
nothing; the deliverer (§ Answers) checks the board file every three seconds in every session, pane or not, and acts only in the one that holds the mark (§ Who delivers). Once open, the pane checks the file's modification time every three seconds and re-reads it
when it moved; every minute it re-reads the file and the live column whatever happened.

The option `boardAutoOpen` (`/plugin` → we → Configure) opens it at session start: `off` (default),
`on` (every session), `orchestrator` (only the session whose companion pin holds `roles.coordinator`
in the repo's crew, checked by `scripts/crew.py is-role coordinator`; crew file:
`references/companion-session.md` § Crew); a session `wclaude --start` started (`WE_START=1`) opens
it whatever the option. Opened unasked, the pane needs 144 terminal columns and waits
undrawn below that until you widen the terminal or run `/board`.

## The file

**One folder per crew.** A crew's state directory (`crew.py state-dir`) is `WE_STATE_DIR` when set,
else the crew's `state_dir` (a `~` path or one relative to the crew file in the repo's main worktree, so every worktree shares it), else `~/.claude/we-state`.
In a repo with a crew the board is the crew's `board.file` when it names one (relative to the crew
file), else `<state dir>/board.json`; the board's logs, its crew stamp and
`l0-served.jsonl` sit in that folder. A second crew on the same machine sets `state_dir` to a folder of
its own and moves an older shared board there once with `scripts/state_move.py` (dry run, then
`--apply` while none of its sessions runs; the sources stay as `<name>.migrated-<date>`). A session
without a crew reads the plugin option `boardFile` (`~/` and a relative path count from the home
folder), else `~/.claude/we-state/board.json`; the option never beats a crew. `board.py` without
`--board` writes the crew's board; `board.py path` prints it, `--crew-only` only when it is not the
default board. Without the file the pane says so and points here.

**Crew guard.** Each board carries the crew that owns it in a stamp beside it (`crew.id` for
`board.json`, `<stem>-crew.id` otherwise), left by the first write of that crew to its own board. A
writing `board.py` verb refuses (exit 3, naming both crews and `--board`) when the session's crew is
not the board's: a session without a crew (no crew file, an unreadable one, or a pin
`WESIDE_COMPANION` that is no member of the cwd's crew) on the default board, or any session on a
board stamped for another crew. `path`, `check`, `escalation list` and `escalation count` only read
and pass. An explicit `--board` on an
unstamped file passes. The crew's id is its repo's address once there is one, before that a path; the
first write after the first push renews a stamp that holds the crew's own earlier path
(`crew.py` `same_crew`), and another address stays another crew. The role hook names a state directory another crew holds (one line, with the
fix) and a plugin older than the user install that a project-scope install keeps in place.

**Logs per board.** Every JSONL file beside the board carries the board file's stem: `board.json`
keeps `board-answers.jsonl`, `board-questions.jsonl` and the rest; `acme-board.json` writes
`acme-board-answers.jsonl` and so on, and counts its `Q`/`D`/`E` ids on its own. Below, the
names are those of the default board.

```json
{
  "updated": "2026-10-30T18:10:00+01:00",
  "updated_by": "Orchestrator",
  "priorities": ["…"],
  "news": [
    { "id": "N1", "kind": "gate", "title": "v2.4.1 is tagged, prod still reports v2.4.0", "ts": "2026-10-30" }
  ],
  "owner_queue": [
    { "id": "Q1", "session": "lead", "key": "PROJ-40", "ask": "Live test AC 16",
      "since": "2026-10-30", "recommendation": "tonight" }
  ],
  "sessions": [
    { "name": "lead", "role": "master", "companion": "Lead", "parent": null, "keys": ["PROJ-40"],
      "topic": "Handoff", "now": "waits for the live test", "state": "wait-owner", "pr": null,
      "priority": 2, "direction": "test live", "note": null,
      "cwd": "/home/me/work/lead", "session_id": "0b5c1e2a-7f3d-4c11-9a8e-1d2f3a4b5c6d" }
  ]
}
```

| Field | Meaning |
|---|---|
| `updated` | ISO timestamp of the last write; `board.py` stamps it on every write of the coordinator (a worker's `set` leaves it); the header shows its age, yellow from 2 h, red from 8 h |
| `updated_by` | who wrote it, shown beside the age |
| `answer_prompts` | optional `accept`, `accept_hand`, `accept_task`, `deny`, `followup`, `followup_route`, `update`, `withdraw`, `update_asker`, `rebuild`, `pr_merged` and `pr_closed` texts the deliverer sends (§ Answers, § Refresh) |
| `priorities` | a list or one string; the pane shows it as one dimmed line under the header, a list joined with ` · ` |
| `news[]` | optional: short items for the owner with `id`, `title`, `body`, `ts`, `kind`, each with a **Read** button (§ News); `board.py` writes `info`, `gate` and `todo` (`news add`; the bundle, an escalation at stage `bundle`, a signal `S<n>` with `for` the role and `key`, § Several humans; staging past its SLA) and `escalation` (a record at stage `escalation`, with `for` the role waited on, shown in the log) |
| `log[]` | optional, written by `board.py`: entries kept for the record (`decision`, `sample`, older news without an id), the newest 50; the pane folds them under the news (§ News) |
| `notes` | optional, older: one free text, folded under the news to its first line (§ News) |
| `staging` | optional, written by `board.py staging`, `book` and `unbook` only: `synced`, `repo`, `sla_hours`, `booking` (`issue`, `holder`, `until`) and `acceptance` (`issue`, `rc`, `opened`, `due`, `keys`, `past_sla`, `news`), each `null` when none is open; the pane draws one `◇ Staging` line per open one, a booking past its `until` as expired, and the past-SLA mark with the block's `sla_hours` (§ Staging) |
| `owner_queue[]` | questions only the owner can answer, oldest `since` (YYYY-MM-DD) first, its age in days yellow from 2, red from 7 |
| `owner_queue[].id` | the question's id; without one the row has no answer buttons |
| `owner_queue[].session`, `.key`, `.ask`, `.recommendation` | who asks, the ticket, the question, the asker's recommendation; **Accept** shows only with a recommendation, **Deny** always |
| `owner_queue[].to`, `.to_name`, `.label` | optional: a question `board.py ask --to` sent to a human on another machine, that human's name and the ticket label it carries (§ Several humans); its answer comes from the ticket, so the card shows `waiting on <to_name> (label <label>)` and only **Withdraw** |
| `owner_queue[].key_title`, `.cause`, `.ts` | the ticket's title, why the owner is asked (`merge-go`, `plan`, `prod`, `cut-fence`, `access-click`, `window-go`, `info`; a `window-go` is a go for what a session is about to do in its own window: the owner's answer on the board or in weside is the go, and what only a person at the machine can do stands in the `ask`; a `prod` question names the version in the first sentence of its `ask`, so the reader sees what the yes releases) and when it was posted (ISO UTC); `board.py ask` writes all three |
| `owner_queue[].pr_url`, `.one_way` | the open PR a `merge-go` question is about and its one-way class (`board.py ask --pr`, `--one-way`); with both, the card shows `merge go (<class>): <url>` and names **Accept** **Go** (it writes `accept`, the owner's go: the deliverer sends `accept_hand`, § Answers, and the asking session arms the PR with `arm_pr.sh <PR>`), and `board.py close-merged` closes it once the PR is merged or closed |
| `owner_queue[].kind`, `.source`, `.owner` | `task` (`board.py ask --kind task`: the card offers **Taken** in place of **Accept** and stamps `taken`; the deliverer sends `accept_task`, § Answers); where the ask's fact comes from (`--source`, shown dimmed under the ask); the member who owns the subject (`--owner`, or `--component` resolved through the crew's `members.*.components`): the deliverer sends that session a copy of every answer (§ Answers) |
| `owner_queue[].urgent`, `.obsolete` | `true` for a question asked `--urgent` (listed first in the bundle); the reason a question became moot (`board.py blocked --clear`, § Blocked workers) |
| `sessions[].name` | the session's name as `claude agents` lists it; the live column matches on it |
| `sessions[].role` | `master` or `worker`; `board.py set` writes it on the caller's own line from `WE_ROLE`, which every start sets (launcher and its `--resume`, `start.py launch`, `we-worker`); a session other sessions name as `parent` counts as a master |
| `sessions[].parent` | the master a worker reports to; workers are listed under it |
| `sessions[].state` | `build`, `ci` or `active` (● runs), `wait-owner` (◉ waits, listed first), `idle`, `parked` or `done` (○ rests); anything else `?`. `board.py`'s `SESSION_STATES` owns this list, the pane's `SESSION_LAMPS` (`hooks/board/board.ts`) follows it in the same order |
| `sessions[].since` | `YYYY-MM-DDTHH:MMZ`: in this state since; a wait (`waiting_on`) is such a state, so `board.py set waiting_on=…` moves it |
| `sessions[].waiting_on`, `.sla_due` | the role key (or `human`) the session waits on, and when that wait passes the SLA (`YYYY-MM-DDTHH:MMZ`, the crew's `sla.hours` counted only inside `sla.daytime` in `sla.tz`); written by `board.py set` and, for a blocked worker, `board.py blocked` only (§ Questions and decisions) |
| `sessions[].blocked` | a worker waiting on a permission prompt or on a reply: `kind`, `starter`, `starter_session_id`, `key`, `since`, `waiting_for`, `command` (§ Blocked workers) |
| `sessions[].updated_at` | `YYYY-MM-DDTHH:MMZ`: when the line was last written; `board.py set` stamps it, a hand write should too. The pane shows the line's age (this, else `since`) beside its lamps: dim while fresh, grey from 6 h, red and marked `stale` from 24 h; a stale line folded into **+ N idle/other** is counted on that button (`(1 stale)`), never hidden without a trace |
| `session_age_hours` | optional `{"grey": 6, "stale": 24}`: moves both age thresholds (board.ts `SESSION_AGE_HOURS`); a pair that is not `0 < grey < stale` is ignored |
| `sessions[].priority` | a number, lower first; sessions without one after those with one; shown as `P<n>` in the title, or before `direction` |
| `sessions[].cwd`, `.session_id` | optional, never shown: the directory the session runs in and its Claude Code session id (`board.py set` refreshes both on its own line; two live sessions sharing a name keep the first one's id, and one session keeps one line; the coordinator restarted under another name binds its line with `board.py set --for <its name> session_id=self`), so the orchestrator keeps the list of its masters and can restore one after a workspace crash in the right directory with `claude --resume <session_id>`; a master's `cwd` is also the repo its work tree is read from (§ Work) |
| `sessions[].work` | optional: a master's ready work tree, which replaces the derived one (§ Work) |
| `companion`, `keys`, `topic`, `now`, `pr`, `direction`, `note` | shown as written: name in brackets, ticket keys, topic (dimmed), current step, PR number, `P<priority> · direction`, a warning line; a worker shows lamp, name, keys, PR, live status, start lamp and `now` on one line |

Every field but `sessions[].name` may be missing or `null`; the pane leaves it out.

## Answers

Each question with an `id` carries the buttons **Accept** (only with a `recommendation`; **Go** on a
one-way merge question), **Deny**, **Follow-up** and **Update**; a question
sent to a human on another machine (`to`) carries only **Withdraw**; a companion's question from weside carries the first four (§ The crew in weside); each news item carries **Read**. A press appends one line to `board-answers.jsonl` in the board
file's folder (default `~/.claude/we-state/board-answers.jsonl`) and never writes `board.json`, so
an `owner_queue` item keeps no answer: `board.py show <Q>` prints the question with its answer lines
and its status, the read before any session repeats it or writes the same answer again; `show <Q>
<Q>…` (or `--line`) prints one status line per id, the text to pass on:

```json
{"id": "Q1", "answer": "accept", "ts": "2026-10-30T17:12:00.000Z", "session": "Orchestrator"}
```

| Field | Meaning |
|---|---|
| `id` | the question's `owner_queue[].id`, or the item's `news[].id` |
| `answer` | `accept`, `deny`, `followup`, `update` or `withdraw` for a question, `pr_merged` or `pr_closed` when `board.py close-merged` closed it (with `pr`), or when an Accept found its PR merged (`detail: already_merged`); `read` for a news item; `rebuild` for Refresh's request (id `rebuild`, § Refresh) |
| `ts` | when it was pressed, ISO UTC |
| `session` | the name of the session the line was written in, as `claude agents` lists it; `null` when the live column does not know it |
| `ask`, `recommendation` | the open question's ask and recommendation, verbatim, on a line `board.py` wrote; a pane line takes them from the board item when it is delivered |
| `via`, `quote` | only on a line `board.py answer` wrote (`chat`, and the owner's own words when given), `board.py signals` read from a ticket (`ticket`, and the reply; § Several humans) or weside sent (`weside`, and the message) |
| `pr` | also on every Accept of a `merge-go`: the PR it lets go |
| `head` | on an Accept of a `merge-go` the head the question was asked on, as information for the session that arms |
| `answered_from`, `through` | on a line from weside: the entry's `answered_from`, and for `companion` its name: one line, letters, digits, space, `-`, `.` and apostrophes, at most 60 characters; left out when nothing remains. `board.py show` prints both |
| `entry_id`, `answered_at` | on a line from weside: the answer's id there, by which a repeat is found, and when it was given; `ts` is when it took effect here |

An older log also holds `stale_head` lines (with `head_now`), from when a yes counted for one head:
they stay readable and close nothing; nobody writes or carries them any more.

The file only grows (`answer.py` and `board.py` append with `O_APPEND`, nothing rewrites it);
`board.py` removes the question from `owner_queue`, or the item from `news`, once handled (§ Pruning). The pane
shows the newest answer beside the question (`✓ accepted 18:12 UTC (Orchestrator)`), so nobody answers
twice, re-read with the board's three-second watch.

### Where an answer takes effect

One function applies every answer: `apply` in `hooks/board/answer.py`, for a press in the pane,
`board.py answer`, a reply read from a ticket and an answer from weside. Its docstring has the order
and the reasons. What a reader of the board sees of it:

| The answer | What happens |
|---|---|
| an Accept on a `merge-go` whose PR has another head than the question | it counts: the yes covers the matter, and the asking session judges whether it still holds |
| an Accept on a `merge-go` whose PR is merged | the question closes as `pr_merged`; nothing is armed and nobody is told to ask again |
| the PR's state cannot be read (`gh` down or slow) | a click counts as before; an answer from weside waits and is tried again |
| any answer on a question that an answer closed | no answer line; a `duplicate-answer` line in `board-questions.jsonl` (none for a second Accept once the question is off the board) |

The state is read before the board's lock is taken, so a hanging `gh` holds nobody up. A yes to a
merge holds on a later head unless behaviour changed or a security or architecture concern is new;
the asking session judges that itself, no script compares heads, and it asks again only then. A Codex
finding skipped on the yes is carried over as § Answers given in a chat, the go comment, says. The
delivered text says so and names the head the question was asked on, whatever `answer_prompts` says.

**Accept**, **Deny** and **Withdraw** close the question at once: the card stays dim with the question struck
through, no buttons, the stamp and the delivery line under it, below the open questions for ten minutes
after the answer (`STRUCK_SHOWN_MS`); after that the pane hides it unless its answer is still
undelivered (the stuck answers), whatever the board file still lists,
and the next board write drops it once its asker has the answer (§ Pruning). A
later line on that id changes nothing and is not delivered; a follow-up question takes a new id.
**Update** asks for a check: the question keeps its buttons until the orchestrator rewords or removes
it, and its `✓ update asked` lapses with the orchestrator's next write of the board file (a newer
`updated`). **Withdraw** goes to the asker as `<id>: withdrawn on the board; take its label off the
ticket and say so in one comment there`. **Read** sends nothing: the item leaves the pane.

### Delivery

The pane sends nothing itself. Questions are posted by their asker; the coordinator delivers and
tidies, it is no post office. One deliverer at a time carries every answer line: the board module in
the coordinator's session, or in its deputy's while the coordinator is gone (§ Who delivers). It runs
from session start, pane open or not, every three seconds, and at once after a press in that session. The pane says it in red above the queue when neither names a
coordinator, when a press (a line without `via`, or one from weside) has had no verdict from any recipient for five
minutes, and as `delivery broken since <time> (<reason>)` from the second delivery in a row that
failed (`owner` copies and late answers aside); the event poller pushes that once per outage (`delivery_broken`). Per line it writes one row per recipient to
`board-deliveries.jsonl` beside the answers file (through `hooks/board/deliveries.py`, append-only):

```json
{"id": "Q1", "answer_ts": "2026-11-03T16:00:01.000Z", "to": "lead", "role": "asker", "click_ts": "2026-11-03T16:00:01.000Z", "ts": "2026-11-03T16:00:03.000Z", "delivered": true}
```

| Recipient (`role`) | When | Carrier | Delivered when |
|---|---|---|---|
| `coordinator` (the orchestrator) | always, unless the line came from its own chat (`via: chat`, `session` = the orchestrator) or goes to its asker directly (`answer_to: asker`; a Follow-up still names whom to talk to) | a prompt as if typed: `<id>: proposal accepted` (an Accept on a one-way `merge-go` with its PR, **Go**: ``<id>: the owner's go on <pr_url> — the asking session arms that PR with `arm_pr.sh`; `board.py show <id>` keeps the go``; **Taken** on a task: `<id>: taken — the owner does this task; do not do it yourself`), `<id>: proposal denied`, `<id>: follow-up. Complete the question with what it lacks (options, consequences, recommendation) and offer to talk it over.` or `<id>: please check whether this question is still current and correctly worded (goal still active? needs an update?)`, then where it was written (`(answered from the board pane in <session>)`, `(answered in the chat of <session>)` `(answered on ticket <KEY> (<human>))` or `(answered in weside, entry <id>)` (`in weside, through <name>, entry <id>` when a companion passed it on) after a space: transparency, no check), then on lines of their own the question (`The question: "<ask>"`), its recommendation (`The recommendation accepted: "…"`, `denied` on a Deny) the owner's words when the line has a `quote`, on an Accept of a `merge-go` the head it was asked on and when the yes holds on a later one, and on any other answer from weside that an entry id seen before is a repetition | the session stored the prompt as a user row |
| `asker` (`owner_queue[].session`; the live name of its `asker_id` when a live session has that id) | unless the line was written in the asker's own session, or the asker is the coordinator (its `coordinator` prompt carries the answer, and its delivered row lets `prune` drop the question); a question no longer on the board has none | a message to that session: the same text, for **Update** `check whether <id> is still current and well worded; re-ask it with a new id or withdraw it` | the engine queued it there |
| `owner` (`owner_queue[].owner`) | unless it is the coordinator, the asker or the session that wrote the line | a message to that session: the coordinator's text plus `(copy for the owner of this subject)`; a refusal is a ledger row only, no routing line | the engine queued it there |
| `starter` (`owner_queue[].starter`) | only on a question with `answer_to: asker`, once the asker refused or was not reached | a message to the asker's starter: the asker's text plus `(for <asker>, which did not take it: carry it on or act on it)` | the engine queued it there |
| `asker_late` (the asker once more) | the asker was not reachable or gone when its answer came and runs again within seven days (§ An asker that was away) | a message to that session's id, a prompt when it is the deliverer's own: the asker's text, when the answer was given, who has had it since with the request to ask there first, and to check before acting that the situation is still the same | as `asker`, or `coordinator` for a prompt |
| `route` (the orchestrator) | the asker was not reached (with `answer_to: asker` and a starter: the starter was not reached either) | a prompt: `<id>: the owner's answer (<kind>) did not reach <asker> (<reason>); wake that session or route the answer` | as `coordinator` |
| `route` on a Follow-up (the orchestrator) | on a question with `answer_to: asker`, once the starter took a Follow-up the asker did not | a prompt: `followup_route` naming the starter, `<id>: Follow-up → tell the owner in one line: talk to <starter> (<cwd>). Do not answer or relay it yourself.` | as `coordinator` |

**`board.answer_to`** decides who carries an answer: `asker`, the default, or `coordinator`, the
opt-out. The crew file's value beats the asking repo's `.weside/config.json`, so a companion asks
the same way from any repo. `board.py ask` stamps the question with `asker_id` (the
asking session's id; an asker name two sessions hold is sent again to that id) and the launcher marker's `starter`, both only when `--session` is the
caller itself, and, under `asker`, `answer_to: asker`. On
such a question the asker gets the answer as above and the coordinator nothing while that works
(the board shows the answer); an asker that is gone hands it to its starter (role `starter`), and only when that
fails too does the coordinator get the routing line. A **Follow-up** on such a question sends the
asker the `followup` text (complete the question with what it lacks and offer to talk it over, the
starter the same text when the asker is gone) and the coordinator `followup_route` (`<id>: Follow-up → tell the owner in one line: talk to <asker> (<cwd>). Do not answer or
relay it yourself.`, the window from the asker's board line `cwd`); when the starter took it, a
second `followup_route` names the starter. Without a starter the `followup_route` waits
for the asker's delivery: an asker not reached leaves only the routing line. A question without the
stamp keeps the coordinator's full text. Once the question has left the board, an answer
that the asker (at once or late) or its starter took still owes the coordinator nothing: the deliverer reads the stamp
from the `posted` line in `board-questions.jsonl`.

The board's optional `answer_prompts` words these texts in the orchestrator's own language, `{id}`
standing for the question's id, `{pr}` for its PR link and `{who}` for the session a `followup_route` names: `{"accept": "{id}: Vorschlag angenommen"}`;
`update_asker` is the asker's Update text, `accept_hand` (the go on a one-way PR, armed by the
asking session) and `accept_task` (the owner does it) the two Accepts with a meaning of their own
(never `accept`'s text); a kind it leaves out keeps the default. A key that names no kind here (an older `discuss` or `info`) is ignored, and the deliverer skips an answers line of such a kind.

Outcomes, each a row (readers fold the rows of one `id`, `answer_ts` and `role` to the newest `ts`):

| What happened | Row | The pane under the stamp |
|---|---|---|
| both reached | `delivered: true` per recipient | `→ delivered to <asker> 16:08 UTC` |
| the asker is unknown by that name, carried by two sessions, or stopped | asker `delivered: false` with the engine's reason; the routing prompt | `not delivered, with <orchestrator> (not reachable)`, `(name not unique)` or `(gone)` |
| the asker's session holds the message (a `[Cross-session delivery notice]` naming it, usually another permission mode) | asker `delivered: false, reason: held`; the routing prompt | `not delivered, with <orchestrator> (held)` |
| the orchestrator's prompt is never stored (30 s idle after it; a turn that ends meanwhile is no miss, the prompt may be queued behind it) | `reason: resubmitted`, the prompt once more; still none after another 30 s idle: `delivered: false` and a toast there | `not delivered, with <orchestrator> (not stored after a resubmit)` |
| the coordinator carried the answer itself (it woke the asker with the answer in its start brief) | `board.py delivered <id> --by wake [--session <name>]`: one `route` row `delivered: true` to that session (default the asker), `reason: by wake`, through `deliveries.py`; it refuses an unknown id and one without an answer | `→ delivered to <asker> 16:08 UTC (by wake)`: a delivered `route` row to another session than the coordinator wins over every refusal; the routing line itself (`to` the coordinator) still shows `not delivered, with <orchestrator>` |
| an asker that was not reachable runs again within seven days | its own row stays; one `asker_late` row `delivered: true`. Away again: no row, the next try a minute later. Any other refusal, or a held notice: `delivered: false`, which ends it | unchanged: it says who got the answer first |
| the orchestrator's session is not running | a pane whose live column names it gone writes `delivered: false, reason: coordinator not running` for an answer a minute old with no row and owed to it (not one written in its own chat); the deliverer delivers it once it runs, its newer row replacing the marker | `not delivered, with <orchestrator> (not running)` |

On start the deliverer reads the ledger first: a key with a verdict is never sent again, a key with
no row or only a marker or resubmit is. So after a restart it carries every line that arrived while
it was down. Its first start ever writes one row `{"epoch": "<ts>"}` and carries only lines newer
than that; older lines, hand-written ones included, are never sent. Lines with a kind outside the
five (older hand-written lines with `decided` or a sentence) are read without error and never sent;
the pane shows the last known answer instead. A failed ledger write is logged and the line is
carried again on the next pass.

### An asker that was away

An answer whose asker was not reachable goes to starter or coordinator at once, and to the asker itself
when it runs again within seven days: once, and only the newest answer of its question. While one waits
the deliverer lists the sessions once a minute.

- It is the session with the question's `asker_id`, resumed. Else it is the one running session with the
  asker's name, if `crew.py deliverer` prints that name: a member is started fresh under its name, any other name may be
  somebody else's by now. While two sessions carry the name, or the crew of the one is not known, nothing goes out.
  Both look at the sessions `claude agents` lists for the deliverer: one under another config folder is not seen.
  A consultation under a member's name is passed over where the listing tells it is a worker; one it does not tell apart counts as the member.
- A question no longer on the board is read from its `posted` line in `board-questions.jsonl`.
- Nothing goes out for a question that was replaced, superseded, withdrawn or closed with its PR since, for a go on a
  one-way PR a later question was asked about, nor to an asker that
  has the answer already as the starter or the coordinator.
- Starter and coordinator take their turn first, so the text can name who has the answer.
  Once the asker has it, a coordinator that was away too gets no routing line any more.

### Who delivers

The coordinator is the session whose name equals `updated_by`, or, while that field is empty (a
`board.py` write never sets it), the first name `crew.py deliverer` prints. That command lists the
sessions that may deliver on this machine in the order they step in: the coordinator, then the crew's
other members in file order; in a crew of several humans only what this human runs. Each session reads
the list once at its start, only for the crew's own `board.file`, and finds its own name by matching
its session id against `claude agents --json`. A board without a crew has one deliverer.

The mark says whose turn it is: `<stem>-deliverer.json` beside the board, `{"holder": "<session id>",
"since", "expires"}`, good for 60 s and renewed every 20 s, written under the board's lock
(`deliveries.py mark`). Only its holder sends.

| What happens | Who delivers |
|---|---|
| the coordinator runs | the coordinator, which takes the mark as soon as it is free |
| the coordinator is gone, or hangs without renewing | the first deputy that runs, within two minutes: each place in the list waits five seconds longer for the expired mark |
| a session cannot send (a background job has no `$.session.send`) | the next one: that session hands the mark back once no prompt of its own waits, writes no refusal and takes no turn again until it restarts |
| a deputy has held the mark for ten minutes | the coordinator if it runs, else a deputy takes a new turn |

A deputy carries a line once it has seen it for ten seconds. The coordinator's own copy travels from it as a
message; while the coordinator is not reachable that copy stays owed (`coordinator not running`), and
the coordinator carries it once it is back.

Before each send the holder reads the mark and the ledger again: a session that lost its turn meanwhile
sends nothing, and a key with a verdict is not sent twice. A deliverer that dies between a send and its
ledger row leaves one answer the next holder sends again; the text says how to tell (§ Where an answer
takes effect).

### Answers given in a chat

When the owner answers a question in a session's chat instead of the pane, that session writes it
back, and the deliverer carries it like a press:

```bash
python3 <plugin>/scripts/board.py answer Q1 accept --session lead --via chat --quote "go ahead"
```

`--text-file <path>` (or `-` for stdin) takes the owner's words in place of `--quote`, so a code
span in them never meets the shell.

It refuses, writing nothing, an id in neither `owner_queue` nor `news` and a kind outside `accept`,
`deny`, `followup`, `update`, `withdraw` (the human's take-back of an `ask --to` question,
which closes it like Accept or Deny); it opens `board.json` read-only and prints the line it wrote. A
second answer on an id an Accept or Deny already closed (the owner answered twice) is a duplicate:
no answer line, so nothing is carried again, one `duplicate-answer` line in `board-questions.jsonl`,
and exit 0 with `<id> is closed by <kind>; recorded as a duplicate, nothing runs again`. `--board FILE` names another board file. Without that line
the question stays open on the pane.

**The go comment.** An Accept on a one-way `merge-go` question that carries a Codex finding posts
one PR comment through `gh` (the session's GitHub identity), from every answer path (`answer.py`
`post_go`). Its first line is exactly
`<!-- board-go Q<n> head=<the question's 40-hex head sha> -->`, then the owner's answer quoted (the
chat's `--quote` or the message from weside, else `Go (Accept on the board)`; words a companion passed on never go there, the fixed line stands in their place, and its name stands as code without its digits), the finding and the asking session's reason. A
CI job counts that marker on the PR's current head as the skip of the findings named as `Codex #<n>`, so it clears nothing on a later head. The marker records the answer the board holds; it is no proof of who gave it, since
any session with the same identity could post the line (the crew does not guard against its own
sessions, so a job reads it only from the bot identity and only on the current head). Each post leaves one `go-comment` line (`ok`, `pr`, `head`, `url` or `error`) in
`board-questions.jsonl`. A failed post is never silent: the answer line stands, `answer.py` exits 3
and the pane shows a toast, `board.py answer` exits 3 with the reason on stderr; the same Accept
again (`board.py answer <id> accept --session <name> --via chat`) posts it, also after the question
left the board, and a posted comment is never posted twice.

When a skipped finding blocks a later head, the session that finishes the work may carry the yes over
itself: it compared both heads and the matter is the same, and it names only findings the question
named. A new finding always needs a question. Its comment, posted after the review of the new head:

```text
<!-- board-go Q<n> head=<the new 40-hex head sha> -->
Carried over by <session> from head <the question's head sha>: compared, the matter is the same.
Codex #<its number in the review of the new head> <the finding as the question named it>
```

## Questions and decisions

`board.py` (in the plugin's `scripts/`) writes `board.json` only through one locked writer: an
exclusive lock on `board.json.lock` beside it (10 s, then it gives up naming the file), a fresh
read, then a temp file and `os.replace`. A hand write between that read and the replace is lost.
The JSONL files beside the board only grow (`O_APPEND`, one whole line per write). A line that
records a board change is appended after board.json was replaced, still under the lock, so a failed
write leaves no line.

A refused value prints the valid values and one line `corrected call: board.py …` with the value
it likely meant (`state=working` → `state=build`, a member's name in `waiting_on` → the role it
holds, a field passed as a flag `--now x` → `now=x`, an answer kind `no` → `deny`).

**`set` — the session's own line.** `board.py set now="<step>" state=<state> waiting_on=<role>`
writes the line whose `name` is the caller's, as `claude agents --json` lists it for its
`CLAUDE_CODE_SESSION_ID` (the line takes the caller's `session_id`; without a line of that name the line
with that `session_id` takes the new name, else one is appended with both; a session without
a name is told to `/rename` first; `--session <name>` is only checked against that name). Only `waiting_on`, `state`, `now`, `topic` (one line), `keys` (comma-separated, each a match of
`naming.key`; an empty value clears it) and `epic` (a ticket key or an epic number, read by
`scripts/epic_state.py`), `wake` (one line: the checkable trigger that wakes a parked session) and `memory`
(one line: the session's own memory file or heading, which a fresh start without a companion is told) are settable; `state` takes
the values of `sessions[].state` above, `waiting_on` a role key or `human`. `--for <name>` writes
another session's line and is the coordinator's (`roles.coordinator`). A new `waiting_on` stamps
`since` and `sla_due`; the same role keeps both; another role resets them; `waiting_on=` on a waiting
line clears all three and on any other line changes nothing, so a hand-written `since` survives.
`state` and `now` never touch `since`; every `board.py` write of the coordinator stamps `updated`, none writes `updated_by`.

**`ask` — a question for the owner.** Any crew session asks its own question with `board.py ask`,
whatever its role; a worker asks its starter, which posts it. The coordinator keeps the queue tidy
and carries only what the deliverer could not deliver. The call is
`board.py ask --key <KEY> --key-title "<title>" --ask "<question>"
--recommendation "<recommendation>" --cause <cause>`; `--session <asker>` defaults to the session's
own name as `set` finds it. `--text-file <path>` (or `-` with a quoted heredoc on stdin) takes the
question in place of `--ask`: inside double quotes the shell runs a `code span` and leaves an empty
gap, and a refusal whose text shows such a gap names `--text-file`. A missing or blank field, a key outside the
crew's `naming.key` or a cause outside `board.py`'s `CAUSES` is refused, one line each, before anything runs.
A `merge-go` question also needs `--pr <ref>` (a URL, `<owner>/<repo>#<n>` or a number) on a PR
`gh pr view` reads as `OPEN`; a merged or closed one is refused before the reader, so no question
asks about a merge that already happened. A text that asks to merge a PR without `--cause merge-go
--pr` is refused with the complete command: only a merge-go question posts the go. `--one-way <class>` (merge-go only) marks a one-way PR:
the card offers the link and **Go**: an Accept is the owner's go, and the asking session arms the
PR with `arm_pr.sh <PR>` (no approve on GitHub is the go). The helper reads no board: it names the
one-way class on its output and on the PR, and refuses the class only to a worker. The item keeps the
PR's head sha (`head`). A one-way PR has one open question: a second one-way ask on the same PR is
refused naming the open one, and `--supersede` posts it and takes every open one-way
question on that PR off the queue, each with a `superseded` line naming the new id in `by`, so the
owner's yes only ever meets the newest question. `--codex-finding "Codex #<n> <text or link>"` (the finding's number in the review first, else the ask is refused; repeat it for each skipped finding) with `--codex-reason
<text>` (one-way only, both or neither) names the Codex findings the asking session skips: the ask gets
the line `On yes the Codex finding counts as skipped: <finding>; <finding> (reason: <reason>)`, and the owner's
Accept counts as that skip (§ Answers, the go comment). `board.py close-merged`
(also run by `bundle` and `/we:merged`) closes every merge question still in `owner_queue` whose
PR merged or closed, in whichever repo its `pr_url` points, and prints `closed <id>: PR <state> <url>`
per question: one a Go closed already leaves the queue with one `closed` line in `board-questions.jsonl`;
an open one (for the human, merging by hand is the yes) gets the answer line `pr_merged` or `pr_closed`
with `pr`, which the deliverer carries to its asker like any answer (`Qn: the PR was merged by hand; the question
is settled (<url>)`) and `prune` drops once carried; a later answer on it is a duplicate, a press on
its card writes nothing and shows `Qn is already settled: PR merged`.
Then a cold reader judges the question: one `claude -p` run (the prompt, model and effort of
`templates/cold-reader.md`) in an empty directory, with no tools, no MCP server, no settings files, hooks
off, no session file and the global login, given only the question (the asker's own text: the required-checks line a
merge-go appends reaches the owner, never the reader), the recommendation, the title
and the crew's two labels. It must say what the owner decides and what happens on yes, and it names
form findings: more than one decision, no recommendation, more than three options, another
language than the labels. A question that passes lands in `owner_queue` as `Q<n>` (one above every
`Q` number on the board, in the answers file and in the log), with `since` and `ts` stamped by the
script, and prints exactly one JSON object on stdout, `{"id": "Q<n>", "outcome": "posted"}` (an
`ask --to` on jira adds its `carry` list; everything else goes to stderr). The same question again
from the same session within an hour (same text, key, cause, recommendation and `--to`, no
`--replace`) while the first is still open posts nothing: it prints the first id with
`"outcome": "repeat"` and logs a `repeat` line, so a retry never doubles a question; a re-ask
after a withdraw or an answer posts anew. One that does not comes back, never silently: exit 1 with
`returned to <asker>: <reason>`, the same text as the asker's line's `note`; the owner's news gets
nothing. The asker's next posted question clears a `returned to` note; a note that does not start
with `returned to` is never overwritten, and the refusal and the `returned` line in
`board-questions.jsonl` alone carry the return. A reader that cannot run (no `claude`, 90 s, no parseable
answer) never holds a question back: it is posted unread, stderr says `reader-error: <cause>; posted unread`.

**One open question per key and cause.** An `ask` on a key that already has an open question
with the same cause, PR and `--to` human is refused as a `duplicate` (a line in
`board-questions.jsonl`, naming the open id); `--distinct` posts it anyway when it is another
question. Another open question on the key draws one stderr warning. `--replace <Q>` replaces the
asker's open question `<Q>` on the same `--key`: once the new one is posted, `<Q>` leaves
`owner_queue` and gets a `replaced` line with `by` the new id; an id that is not open, or open on
another key, is refused. An asker who takes a question back without a new one runs
`board.py withdraw <Q>` (§ Several humans).

**An answer worth keeping** is written where the next agent works (`references/code-notes.md`), by
the asker, in the commit it makes anyway: the board is pruned, the code stays.

Every `ask` past the field check appends one line to `board-questions.jsonl`:
`{id?, ts, session, key, key_title, ask, recommendation, cause, outcome, reason?, reader?}`, with
`outcome` `posted` (only then `id`), `returned`, `duplicate` (with `of`), `replaced` (with `by`), `repeat` (with the first `id`), `closed` (`close-merged`) or `pruned` (§ Pruning), and `reader` the reader's raw
`decides`, `on_yes`, `form`. A `posted` line alone also carries `uid` (an id of the question's own,
since the numbers restart on an empty state directory) and `checkout` (the main checkout the asker
works in, null when nobody could tell: then `asked_in` holds the session's id, and the question is
in no document until a listing names that session within five minutes; after that it stays out, and
the command centre marks it `this machine`); the crew document reads them (§ The crew in weside), the
board shows none. A duplicate answer adds a `duplicate-answer` line (§ Answers given in a chat). The
line keeps the question's text after it leaves `owner_queue` (§ Pruning, `close-merged`), so
questions per day and answer times come from this log joined with `board-answers.jsonl` by `id`.
`--urgent` adds `urgent: true` to the item and to its log line; the urgency changes only the order
in `bundle`, never whether the question goes out.

**Waits log.** Whenever a line's `waiting_on` ends or changes (`set`, `blocked`), one row
`{key, session, waiting_on, since, ended, duration_s}` is appended to `board-waits.jsonl` after
board.json was replaced: `key` is the line's first `keys` entry, its `blocked.key`, else the first
`naming.key` match in its name, else null. It is the source of waits by role in the weekly flow
report.

**`log correction` — the human corrected a session.** `board.py log correction <session> <kind>`
is the coordinator's: one line `{type: "correction", ts, session, kind, by}` in the flow log
(`scripts/flow_log.py` owns its path `<flow.log_dir>/sampler-<day>.jsonl` and its line schema).
`kind` is one lower-case token; another role, another kind or an unset `flow.log_dir` is refused and
nothing is written.

### The state text

A crew member's session keeps one short text for the same companion in weside: `board.py state-text`
stores it or prints its form, and the session hears when it has gone stale. The parts, the limits,
who may write, what makes it stale and the files: `scripts/member_state.py`. It leaves the machine
only through the collector (§ The crew in weside), to the circle of the crew. A second crew on one machine needs a `state_dir` of
its own, else a member of the same name can be told the other crew's question number.

### Pruning

Handled entries leave `board.json` without a hand edit. Every `board.py` write runs one pass under
the board lock (`prune` in `board.py`), and `board.py prune` runs it alone and prints the ids:

| Entry | Leaves when |
|---|---|
| a question (or item) an Accept or Deny closed | nothing is owed to its asker any more, since the deliverer finds the asker only on the board: each answer line on the id is older than the ledger's `epoch`, written in the asker's own session, or has an asker row `delivered: true` in `board-deliveries.jsonl` (refused, or not taken 24 h after the answer: a delivered `starter` or `route` row, which the deliverer writes to the coordinator then, `ROUTE_AFTER_MS` in `deliver.ts`, or a delivered `asker_late` row; the newest row of a role counts, so one `held` after its delivery is none). A close no one carried stays however old, a `duplicate-answer` line changes nothing, and a **Go** on a one-way merge-go or an Accept on a `window-go` leaves like any other close: the asker holds the go in its prompt and in `board.py show`, the owner's queue keeps only what waits for the owner |
| a question its asker took back, unanswered | a `withdrawn` or `superseded` line names it (`board.py withdraw`, `supersede`; § Several humans) |
| a news item | its newest answer line is `read` |
| a `returned` item | at once (reason `returned`): its asker has it |
| a bundle `B-<date>` | 24 h after its `ts` (`PRUNE_AFTER_H`) |
| an escalation item `E<n>`, `E<n>a` | never: `escalation settle` drops it |

Follow-up and Update keep a question. Each drop appends one line
`{id, ts, outcome: "pruned", field, reason, answer?}` to `board-questions.jsonl`
(`reason` `answered`, `withdrawn`, `read`, `returned` or `expired`), so a dropped id is never handed out again. Leftovers from before the pass go on the
first write after the update.

**Parked lines of finished work.** Only the verb `board.py prune [--jira FILE]` also removes
session lines; no other write does. A `parked` line goes when its `epic` and all its `keys` are done:
by the ticket status in `FILE` (a JSON object key → status name, the shape `check --jira` reads) where
it names the key, else by the key's last row in the transitions log. That log holds few epics, so the coordinator
reads the epics' statuses with its ticketing tool first; `prune` prints `kept <name>: no status for
<keys>` for each line that only waits for one. A line stays with a `wake` trigger (a bare dash is none), a
`waiting_on`, an open question of its session, a crew member's name, an open key, neither epic nor
keys, or an `updated_at` less than 24 h old (`PRUNE_AFTER_H`). A trigger written only in `now` is not
read: it belongs in `wake`.

**`remove` — one line by hand.** `board.py remove --for <name> --reason "<why>"` is the
coordinator's; without `--for` a session removes its own line. Only a `parked` or `done` line goes, a
`wake` trigger does not hold it: the reason says why it is over. Both verbs append `{session, to: "removed",
reason, ts, by, line}` to `board-transitions.jsonl`, `line` being the whole line, so a wrong removal is
put back from there; the row has no `key` and changes no story's state.

### Blocked workers

A sampler outside every session (it holds no crew role) polls `claude agents --json` and marks a
worker that sits on a permission prompt or idles on a question with `board.py blocked`. The verb is
its own brake: it re-reads `claude agents --json` and refuses (exit 1, nothing written) unless the
named session is blocked on a permission prompt right now (`--kind permission`) or idle right now
(`--kind chat`), so a forged call writes nothing for a session that is not waiting.

| Call | Writes on the session's line |
|---|---|
| `blocked <name> --kind permission [--starter S] [--key K] [--command T]` | `waiting_on: human`, `since`, `sla_due`, `blocked` |
| `blocked <name> --kind chat --waiting-on <role\|human> …` | `waiting_on` (a role key or `human`), `since`, `sla_due`, `blocked` |
| `blocked <name> --clear` | removes all four once; refused while the permission prompt still stands (only a permission wait reads `claude agents --json`, once, before the board lock) |

`blocked` is `{kind, starter, starter_session_id, key, since, waiting_for, command}`: `starter` the
session that started the worker and its id from `claude agents --json` (the prompt hook matches on
it), `since` (ISO UTC) the start of the wait, kept while the same kind is called again, so a chat
wait that moves from the starter's role to `human` keeps it; `waiting_for` the permission prompt as
`claude agents` names it; `command` at most 200 characters the caller already filtered for secrets.
A line that is missing is appended with `name` and `session_id`; no other field is written; a
`--key` outside the crew's `naming.key` is refused. The same call again prints
`board.py blocked: <name> unchanged` and writes nothing. A session that sets its own wait with
`set waiting_on=…` ends the old wait and drops its `blocked` mark. The prompt hook
`sampler_on_prompt.py` names a blocked line once per wait to its starter (a `chat` wait also to
the coordinator), the command JSON-quoted and labelled as data; the coordinator hears of an open
permission prompt from the event poller alone (§ Event lines).

`--clear` prints `{cleared, kind, key, since, duration_s, obsolete}`. It marks every open
`owner_queue` question of that session that the wait raised, posted during the wait (cause
`access-click` for a permission wait, `info` for a chat wait), `obsolete: "<labels.prompt_resolved>
<HH:MM>"` (crew time zone): the question stays in the queue, so nobody answers a dead prompt (a
worker its starter answered meanwhile, or one that stopped) and nothing vanishes silently.

**`decision` — an owner's cut, fence or process decision.** `board.py decision <area>
<cut|fence|process> --key <KEY> --text "<decision>"` needs the caller to hold `roles.<area>`; a
decision without a ticket names a plan slug as `--key`, as `ask` does. It writes the `log` entry
`{id: "D<n>", kind: "decision", title: "<area> <kind> <KEY>: <decision>", ts, by}`, then appends
`{id, kind: "decision", title, ts, by, area, decision, key, text}` to `board-decisions.jsonl`.

**`bundle` — a digest.** The coordinator runs `board.py bundle` when a summary helps; it has no
cadence and holds no question back, each one is already its own board item.
It writes one news item `B-<YYYY-MM-DD>` (`-2`, `-3` for a further bundle that day) of kind `todo`,
titled `Bundle <date>: <n> decisions · <m> open questions`, its body one line
`<area>: <kind> <KEY> <text>` per decision since the last bundle, grouped by area, then
`open: Q12 (urgent), Q15 …`, the questions no Accept or Deny closed, urgent ones first and oldest
`since` first within each group, then `obsolete: Q9 (<reason>)` for questions whose prompt resolved
(§ Blocked workers), which the coordinator removes from the queue. Then it appends
the marker `{"bundle": "<id>", "ts": …}` to `board-decisions.jsonl`, so the next bundle shows only
newer decisions. With nothing to show it prints `bundle: nothing` and writes nothing. Before it
writes, `bundle` runs `escalation route`; each open record at stage `bundle` adds one line
`escalation E<n> <KEY>: <question>` after the `open:` line (with `(advice pending)` or
`(advice: <text>)` on a `--touches` record), and the title ends in `· <k> escalations`.

## Escalations

`board.py escalation` holds the decision story between two role holders. It
appends events to `board-escalations.jsonl` beside the board (`O_APPEND`, only grows); a record is
the fold of its events by `id` in log order (`fold_escalations`). A party opens one with
`escalation open --key <KEY> --parties <role>,<role> --question "<q>" --a "<option>" --a-cost "<cost>"
--b "<option>" --b-cost "<cost>" --reversible <yes|no> [--touches <topic>]`.

| Event | Who | Fields |
|---|---|---|
| `open` | a holder of one of the two `--parties` roles | `id` `E<n>`, `ts`, `key`, `parties` (two different role keys), `by`, `question`, `a`, `a_cost`, `b`, `b_cost`, `reversible` (bool), `touches` (`vision`, `money`, `law`, `priority` or null), `stage: self`, `waiting_on` (both parties, comma-joined), `since`, `since_open`, `sla_due` |
| `route` | the coordinator (`escalation route`, also inside `bundle`) | `from`, `stage`, `waiting_on`, `since`, `sla_due`, `advice_from` on a `--touches` record |
| `advise` | the `roles.escalation` holder, `--touches` records only | `by`, `recommendation` |
| `settle` | see below | `stage`, `by`, `outcome`; the record is closed |

`since` and `sla_due` are UTC minutes; `sla_due` is the crew's `sla.hours` counted inside
`sla.daytime` in `sla.tz` (`daytime_due`, the arithmetic of `set waiting_on`).

**Stages.** `route` moves only an open record whose `sla_due` has passed:

- `self` → `escalation` (`waiting_on: escalation`) while the `roles.escalation` holder has a board
  line (`sessions[].name` equal to its slug or name) that is not `parked`; `idle` counts as there.
- `self` → along `crew.fallback` from `escalation` when that line is `parked` or missing: the first role
  somebody holds gives stage `escalation` waiting on that role; `human_bundle`, a chain nobody on
  holds a role or a circle gives stage `bundle`.
- `self` with `touches` → `bundle` with `advice_from: escalation`, whatever the holder's line says.
- `escalation` → `bundle` (`waiting_on: human`).

Entering `escalation` adds one `news` item `{id: "E<n>", kind: "escalation", for: <the role waited
on>, title: "Escalation E<n> <KEY>: <question>", body, ts}`; entering `bundle` replaces it by the
same item of kind `todo` without `for` (one item per id). A `--touches` record entering `bundle`
with its advice pending gets a second item beside the todo, `{id: "E<n>a", kind: "escalation",
for: "escalation", title: "Advice E<n> <KEY>: <question>", body, ts}`: the human's todo keeps
`E<n>`, the holder's advice signal takes its own id, so each id still names one item. `advise`
drops `E<n>a`; `settle` drops `E<n>` and `E<n>a`. Every one of these goes through the locked writer,
and the event is appended after it; a failed board write appends none and changes no item. A
record stays in `bundle` until it is settled.

**List.** `escalation list [--waiting-on ROLE] [--stage STAGE]` (read-only) prints one line per open
record waiting on the role, `E<n> <KEY> <role>/<role> <stage> since <since> due <sla_due>`, or
`escalations: none waiting on <roles>`. A `--touches` record with its advice pending also waits on
`escalation` (its `advice_from`) beside `human`, and its line ends in `(advice pending)`. Without `--waiting-on` it lists the records waiting on the
roles the caller holds; a caller holding none is refused.

**Settle.** `escalation settle E<n> --outcome T`: at `self` a party, at `escalation` the holder of the
role in `waiting_on`, at `bundle` only the coordinator with `--via human` (the human answered on
the board item). A `--touches` record refuses `--via human` with `waiting for the escalation role's
recommendation` until `advise` is in. A settled record refuses every further settle.

**Ticket.** With `board.ticketing: jira`, `open` and `settle` print as their last stdout line
`carry: [{"op": "comment", "key": <KEY>, "text": …}]`: the decision story (question, both positions
with their costs, reversibility, wait) or the outcome. The session posts it with its ticketing MCP.

**Count.** `escalation count` prints `<role>/<role> <n> in <YYYY-Www>` per role pair (sorted, so
A/B and B/A count together) over the records opened in this ISO week, and past two
`warning: <pair>: more than two escalations this week; the right in crew.json is drawn wrong`.
`open` prints the same two lines when its record is the third or later of its pair that week.

## Moves

`board.py select` and `board.py move` move a story between the seven states. Each state's entry rule
is the process template's §Lifecycle (`process/L0.md`); this section names only what the script
adds. Every rule runs before any write; a refusal writes no row, calls no adapter and prints no
`carry:` line, and exits 1.

| Verb | Rule as the script checks it | Refusal |
|---|---|---|
| `select <KEY> [--plan PATH] [--refiner]` | `ENTRY_RULES["selected"]`, in order: the plan on `risk.rules_from` after one fetch (default path `docs/plans/<KEY>-story.md` under `git rev-parse --show-toplevel`); with `--refiner` (a refiner selecting its own story) the story's epic plan on that ref, which must be approved (`status:` starting `approved`, the backlog rule's reading), hold the key on its `line:` and carry no `select: owner`, and the crew must not set `select.refiner: false`, else the product role selects (group `refiner`); without `--refiner` an epic plan that is not approved only prints `warning: epic <EPIC> is not approved (<file> status: <status>); selecting anyway`; the Ready gate's story checks on that blob, the plan-only tier, and, unless that tier is `T0` (no panel; the row and comment say `panel none (T0)`), a green `ready-<KEY>` lens verdict whose subject hash is that blob's (an edit of the excluded parts, such as the updates log or `status:`, keeps it, `lens_verdict.py` § Subject; green with carried warnings counts, § Carried warnings; above the round cap green through a holder's decision, § Round cap; a panel whose plan moved is green in any round once every lens is kept (same AC numbers, no BLOCKING, § Kept lens) or its holder decided on today's plan, § Rebound lens); the checkout's copy of the plan is never read, so a stale or missing one selects what main carries | `board.py select <KEY>: refused (plan on main\|refiner\|ready gate\|tier\|lenses)`, then the group's lines; a later group does not run |
| `move <KEY> on_hold --reopen T` | a non-blank reopen trigger, kept in the row as `reopen` | `board.py move <KEY> <state>: refused: <reason>`, one line per failure |
| `move <KEY> backlog --epic EPIC` | exactly one `*-epic.md` under `docs/plans/` names `EPIC` (`ticket:`, `epic:` or `linked_epics:`), and its `status:` starts `approved` | as above |
| `move <KEY> selected` | always refused: `use board.py select` | as above |
| `move <KEY> in_progress [--fast]` | the key's last row in the transitions log is `selected`; with `--fast` from `backlog` or from no row (the fast lane of L0 §Units: no plan file, row `via: fast`); from `in_review` or `in_test` only with `--reopen "<reason>"` (a revert of the merged PR, a failed test), kept as `reopen` | as above |
| `move <KEY> in_test` | the crew maps an In Test status (`board.states.in_test`, default null: no In Test step) and the key is `in_review`; owned per § Several humans | as above; `the crew maps no in_test status` without the mapping |
| `move <KEY> in_review --pr REF…` | every `REF` (a URL, `<owner>/<repo>#<n>`, or a bare number) is `MERGED` by `gh pr view` and carries `<KEY>` as a whole token in its head branch or title, or on a body line that starts with `Ticket(s)`, `Refs`, `Closes`, `Fixes`, `Resolves` or `Delivers` followed by a colon or directly by a key (a story delivered by a bundle PR or another story's PR); a bare number is refused as ambiguous when the plan's phases name a `**Repo:**` other than the checkout's `origin` | as above |
| `move <KEY> done --already-fixed REF [--comment-file FILE]` | from any state but `done`: `REF` (`<owner>/<repo>#<n>` or a URL) is `MERGED` by `gh pr view`, the PR that fixed the story before it was built; the row says `via: already-fixed` and `pr`, the comment names the PR and adds the file's text | as above |
| `move <KEY> done --walk-only FILE` | from any state but `done`: a story no RC range carries a built commit of, accepted by its walk alone; `FILE` is the walk's comment with a `Not proven:` line; the row says `via: walk-only` and `evidence` (the file's path), the comment is the file's text | as above |
| `move <KEY> done --pr REF… --comment-file FILE` | `/we:merged` (L0 § Lifecycle): last row `in_progress` or `in_review` (with an owner of `in_test`, § Several humans, only from `in_test`); every `REF` (`<owner>/<repo>#<n>` or a URL) `MERGED` and linked to the key; each either changes only docs (every file of `gh pr view --json files` lies under `docs/` or is a `README.md` or `CHANGELOG.md`; `SKILL.md`, `AGENTS.md` and role cards take the RC) or lands in a repo whose `.weside/config.json` on its default branch has no `acceptance.receipts_workflow` (`gh api …/contents`, a 404 is none); the file holds a `Not proven:` line. The row says `via: merged` and `pr`, the comment opens with one `Done at merge: <url> (docs only\|no RC)` per PR | as above |
| `move <KEY> done --comment-file FILE` | the key's last row is `in_review` or `in_test` (`last move is <state>, not in_review`; with an owner of `in_test` only `in_test`, § Several humans), and the file holds a line matching `^Not proven:\s*\S`; the row says `via: comment` and the file's text is the comment. A receipts verdict reaches `done` only through `accept.py` (§ Acceptance), which calls `move_done` in process with the entry; the CLI has no `--verdict` | as above |

`select` has no option that waits for, asks
for or records an approval: the gate, the tier and the lenses decide. Every select also needs the
plan on `risk.rules_from` (`plan on main`), and with `humans` the product role and the state's
owner (§ Several humans).

**Tier.** The repo's `risk.command` (called `<command> --plan <KEY>`; it classifies the Files list
of the plan on `risk.rules_from` and prints line 1 `T<0-3>` or `T<n> one-way <class>`) runs as its
blob on `risk.rules_from` in a scratch `git worktree add --no-checkout --detach` tree at that ref:
the caller's branch never reaches the plan's tier. A classifier that refuses `--plan`
(`unknown argument --plan` or `unrecognized arguments: --plan` on stderr) refuses with `tier not
computed: risk.command on <ref> has no --plan mode`. Contract owner: `scripts/plan_tier.py`. `select` fetches
`origin` first (a failed fetch is one warning). Line 1 outside `^T[0-3]( one-way \S+)?$`, a class
outside `risk.one_way`, a non-zero exit or a plan missing on the ref refuses with `tier not
computed: <reason>`. Without `risk.command` the gate warns `tier check off` and the row says
`tier: none`. `ready_gate.py story` runs the same tier and prints `tier: <line 1>` on stderr.

**Transitions log.** A passing move appends one row to `board-transitions.jsonl` beside the board
(`O_APPEND`, only grows): `{key, from, to, via?, rc?, ts, by, caller?, tier?, carried?, decided?, round?, pr?, reopen?, epic?, ticket}`
(`via` and `rc` on `done` rows only; `carried` on a `selected` row only: the WARNINGs a green
Ready panel carries under `ready_panel.warning_ok_after_rounds`, each `{lens, claim, where}`, also
printed as `carried: <lens>: <claim> (<where>)` lines; the master's worker brief copies them as
must-dos, `skills/master/SKILL.md` § Build (worker brief); `decided` on a `selected` row only: the
lens holders' decisions a Ready panel above `ready_panel.max_rounds` stands on, each `{lens, by,
sentence}`, also printed as `decided: <lens> by <role>: <sentence>` lines; `round` on a `selected` row only, when the
verdict file's round was derived from logged runs (`lens_verdict.py` § Derived round), as
`<N> (derived: …)`, and in a later round `<N> (base: round <M> derived: …)`, also printed as
`round: …`); `from` is
the key's previous row's `to`, `by` the calling session's name (`we-worker close` for its move to
In Review, then with the session as `caller`; `scripts/worker_close.py`, the one closing step after
a merge; a hand move stays possible and the flow report's `Transition writers: In Review` row
counts it as a bypass), `ticket` the transport (`none`,
`pending` while the session still carries the `carry:` ops and the read-back, or `moved` on the row of
a companion's wish: `by` is then the companion, `via` `weside`, `entry_id` the wish's entry, and the
row is written after the ticket was read back (§ The crew in weside)).

**Ticket.** `board.ticketing` picks the transport (`ticket_adapter.py`). `none`: nothing to carry.
`jira`: the script holds no credential; its last stdout line is `carry: [{"op": "transition", "key":
<KEY>, "status": <board.states.<state>>}]`, which the session executes with its ticketing tool and
verifies by re-reading the status; stderr says so before that line (a caller reading `2>&1` still finds the JSON last) and names the fallback when no ticketing tool
answers (tell the starter which keys stay unmoved, never report the move as done). A `done` move adds a `{"op": "comment", "key": <KEY>, "text":
<the acceptance comment>}` after its transition. A move between two states that share a status
(`board.states`) carries no transition and says so. A move to `in_progress` adds the transition of the story's epic
to the same line when the ticket snapshot (**Check**) is fresh and shows that epic on hold, in the backlog or selected; an epic's Done stays the human's. `github-issues` has no transport: `crew.py validate
--strict` refuses it, a crew on GitHub Issues sets `none`. The row is written before the line, so an
unexecuted `carry:` shows in `check`.

**Check.** `board.py check` compares the ticket snapshot beside the board (`<board stem>-tickets.json`,
written on a schedule by `command_center/ticket_fetch.py`) with the log and the board: its open stories
and, with the crew's `flow.board_jql`, the parked ones (else a line says they were not compared), no epic (it has no row of its own) and no finished ticket. Its first line says when the snapshot was taken; a row younger than that is
no drift. A snapshot that is missing or older than `flow.tickets_stale_min` minutes compares nothing: `board.py check: nothing
compared, tickets: …`, exit 2. `--tickets FILE` (alias `--jira`) compares a ticket export instead, which the session fetches with
its ticketing tool in one query (JSON: a list of `{key, status}`, a search result's `issues`, or an object key → status name; the caller picks the scope, e.g. Selected, In Progress,
In Review and Done of the running epics; without Done an uncarried `done` move shows no drift). Neither reads a ticketing system. Lines,
sorted by key:

A status that several states share stands for the last row's state when that is one of them, else for
the first of them after `on_hold` (`crew.py` `state_of_status`, for every reader of a ticket status).

- `drift: <KEY> jira "<status>" board <state>`: the status is not the last row's `to`;
- `drift: <KEY> jira "<status>" board none`: no row, and the status is beyond `backlog`;
- `drift: <KEY> session <name> still holds it (board in_review)`: a `sessions[].keys` entry whose
  last row is `in_review`;
- `error: <KEY> jira "<status>" is no board state`: the run goes on over the other keys.

Beside the board, a story in progress without a row is no drift: one last line,
`in progress without a board row (no drift): <KEY>, <KEY>`, names them all and leaves the exit code
alone. With `--tickets` it is a `board none` line like any other.

Any `drift:` or `error:` line exits 1; none prints `no drift (<n> keys)`. An unreadable or invalid snapshot exits 2.

## Acceptance

`accept.py` (skill `/we:accept`) carries the verdict a repo's receipts job writes for one release
candidate. The job decides; the board re-checks and moves.

**Verdict.** `accept.json`, version 1, in the run's artifact `staging-receipts-<rc>`: `{version, rc,
run_id, run_url, stories: [{key, verdict, oracles: {receipt, ci, walk}, ci_tests, checks: [{id, ac,
persona, status, observed}], walk: [{ac, persona, screen}], suite: {passes, line}, not_proven, owner,
reason}]}`, `verdict` one of `done`, `walk`, `red`, `hold`; `suite` is `main_green.py verdict --json` of
the RC commit; every `done` entry carries it. The contract fixture is `scripts/fixtures/accept/accept_verdict.json`;
a writer pins a byte copy of it.

**Provenance.** `accept.py run --run-id <id>` takes a run id, never a file, and reads before any
download, through one `gh` seam: the run's `path` is `.weside/config.json` `acceptance.receipts_workflow`
(a trailing `@<ref>` ignored) and that file exists on origin's default branch; its `event` is `push` and its
`head_branch` matches `acceptance.rc_tag_glob`; its `head_sha` is the tag's peeled commit
(`git ls-remote --tags origin`) and an ancestor of that branch. Then the artifact must be listed
and not `expired`, and the downloaded verdict must name that `rc` and `run_id`. A failure exits 1
with `refused: run <id> <reason>` (`verdict expired, rerun receipts on the RC` for the artifact) and
writes nothing. Without both config keys it exits 2.

**Per entry.**

| Verdict | What `run` does | Output |
|---|---|---|
| any, last row `done` | nothing (a `done` entry of the RC that set Done queues its missing walk line, below) | `skip: <KEY> already done` |
| `done` | `move_done` with the entry: last row `in_review`, `verdict: done`, `suite.passes: true` (the RC's green suite; with no receipt or ci oracle it alone carries a fast-lane story), every check `PASS` and not `NOT TESTABLE`, every receipt AC checked, a non-empty `not_proven`; the row says `via: receipt` and `rc`; the comment is generated (`Accepted by the receipts job <rc> (<run_url>)`, `Oracle:`, `RC suite:` with a green suite, `Persona:`, one `Observed:` per check, one `Walk after Done:` per walk item, `Not proven:`; Markdown: a ci test and every word with `__` outside a code span stand as inline code). Then its walk items become one line `{…, after_done: true}`, once per (key, rc), also when a rerun of the RC whose `done` row (`rc`) lacks it | the row and `walk: <queue line>`; a refusal prints `board.py move <KEY> done: refused: <reason>` and the run goes on (exit 1) |
| `walk` | one `board-accept.jsonl` line `{rc, key, outcome: walk, acs, persona, screen, ts}`, unless the key already has an open walk from any RC; the story stays In Review and reaches Done with a later RC's `done` entry | `walk: <queue line>` or `skip: <KEY> walk already queued (rc <rc>)` |
| `red` | one line `{rc, key, outcome: red, finding, owner, ts}`; `owner` is the entry's when it names a crew member, else `roles.coordinator` | `route: <member> <KEY> <check id> FAIL — <observed>` |
| `hold` | one line `{rc, key, outcome: hold, reason, ts}` | `hold: <KEY> <reason>` |

A (key, rc) already in `board-accept.jsonl` prints `skip: <KEY> <verdict> already recorded for <rc>`:
a rerun writes nothing twice. A `done` entry is carried as a `hold` with the reason `PR #<n> not in
<rc>` while the candidate lacks the merge commit of a PR of its own repo on the key's last `in_review`
row (other repos' PRs do not count, a key without such a row is not checked); the next candidate closes it. Every op of the run goes into one `carry:` last line.

**Queue.** `accept.py queue` prints one `<KEY> AC<n> <persona> · <screen> (rc <rc>)` per open walk
(a walk line not yet closed, of an RC above the newest prod tag `v*` without `-rc`; the log keeps the others), else `queue: empty`. A walk stays open until `accept.py walked <KEY> --comment-file F` closes it (a new line `{outcome: walked}`); a walk line without `after_done` (a `walk` verdict) closes only on Done, `walked` refuses it; one with it closes only on `walked`. A finding is a fix ticket (L0 § Lifecycle).

**Sample.** After a `via: receipt` row, every `acceptance.done_sample`-th such row in the log (the
crew's `acceptance` block, default 5) adds one `log` entry `{id: S<n>, kind: sample, title: "Sample
<KEY>: accepted by the receipts job, <keeper> checks it post hoc", ts}` and prints
`sample: <KEY> → <keeper>`; the keeper is `lenses.acceptance.keeper`, else `roles.acceptance`.
`via: comment` rows never count; `done_sample: null` writes none. The count is the log's, so it
survives restarts. `lenses.acceptance.sample` stays the lens sampler's (`lens_verdict.py`,
`samples.jsonl`): neither key moves the other's counter.

## Event lines

A crew whose `.weside/config.json` has an `events:` block runs one event poller per project
(`scripts/command_center/event_poller.py`, started by the SessionStart hook `events_on_start.py`,
by hand with `event_poller.py ensure`): it reads GitHub and the cluster for the release path and CI
(an RC verdict, a stuck rollout, a blocked release PR or production tag run, main red, a long
queue, new issues) and routes each event kind to crew roles (`event_routes.py` owns the block's
schema). Each member's session runs a tail
(`event_tail.py`, whose docstring owns folding, digests and the line text) that writes the lines
routed to its roles into its own inbox; a line carries a title only for an issue of an author in
`rc.trusted_authors`. A session in a repo without
the block that the crew's main repo lists in `repos`
gets the tail of the main repo, never a poller of its own. A running session starts its
tail without a restart: `hooks/events_on_start.py`, run in the project with `{"session_id": "<its id>"}` on stdin.

What finds no running session waits in the coordinator's delta, `delta.jsonl` in the folder
`event_poller.py path` prints (its row: the `event_poller.py` docstring); a parked session gets only damage kinds. A damage kind (a blocked production
release) without a receiver goes at once to the coordinator's running session and as one `gate`
news item. A line that came or did not come is traced after `event_poller.py status` (poller, last
round, sources, routes, running tails) in three steps: the poller's `ledger.jsonl` and `delta.jsonl`
(`to`, `reason`); the tail's `presence/<socket key>.json` (`member`, `session_id`, `heartbeat`) and
its `tails/<socket key>.lock`, one lock per socket, so two process hits on one session are the start
hook, not a second tail; the board line (`session_id`, `keys`, `epic`, `companion`).

A route may name `epic_master`: the master session of the event's epic, found over the board's
session lines and the ticket snapshot (`epic_owner.py`, whose docstring owns the resolution). A
master without a companion (`WE_ROLE=master`) runs a tail for it; a worker never does, and a
companion's tail never receives an `epic_master` row, even when its board line lists the epic. The `pulls`
source reads one GraphQL query per repo and round and gives one line per transition and head:
`pr_checks_red`, `pr_conflict`, `pr_review_verdict`, `pr_green`, `pr_merged`, each `PR #<n> <repo>
· <what> · <check or head> · <url>`. A pull request's run queued past its limit (`pr_run_queued_long`) goes to the epic's master too, in its hourly digest, unless a route of its own says else; a run without a story key (a fork, a branch without a key) takes the `run_queued_long` route instead, since it has no epic to find. A `main_red` with failing test ids comes from the RC suite's
issue marker (`event_sources.py`) and ends `· owner <session>`; without a running master of its
epic it lands in the delta as `owner delta: coordinator · <epic>`, and a parked master still gets
it (damage to its own epic). One red run is one message per receiver: whoever got
`rc_verdict_red` gets no `main_red` for it, and the other way round. A marker's line and every RC verdict line name their suite
(RC or night; a verdict line names any other lane, and says `suite unreadable` where the plan log names none). `issue_new` stays quiet for a marker's issue and for `issues.skip_labels`; with a
`red[].repair_branch_prefix` a red run waits for the automatic repair from such a branch
(`event_sources.py`). `event_poller.py owners --since 24h` lists every red event of the
window with its owner: the receiving session and its delivery time, the delta row, or `owner none`.

An open prompt in any session on the host (a permission prompt, sandbox request, open dialog or an MCP tool's `input needed` confirmation,
seen in two samples of `claude agents --json` one minute apart) is one `permission_prompt` event
per session and tool call, its line `permission prompt · session <name> · window <window> · tool
<tool> · open since <HH:MM>Z`. A route with `push: true` also posts that line once to the chat
webhook of `events.push` (the poller itself, through the project's secret wrapper); the line then
ends `· push`, or `· no push: <reason>` and the board gets one `gate` item. A prompt in the
receiver's own session, or no running receiver, goes to the `machinery` member's tail, the
coordinator's delta and the board. A prompt still open 30 min after its line is reported again, then
every 2 h, its line ending `· waiting <h> h <min> min`: only to the running session that started the waiting
worker and to the coordinator's, never as a push, a board item or a delta row; once answered it is never
reported again. Nothing answers or approves the prompt; the human does, in that
session's window.

## Staging

A booking reserves the staging environment for one session; an acceptance is a release candidate a
tester is accepting there. Both live as GitHub issues in the crew's repo (the `origin` of the repo
holding the crew file, else the cwd's), so a scheduled RC job on GitHub reads the same state the
board does. `scripts/board_staging.py` owns the issue grammar, pinned by
`scripts/fixtures/staging/issues.json`:

| Issue | Label (crew `release.*`, default) | Title | Body lines |
|---|---|---|---|
| booking | `staging_booking_label`, `staging-booking` | `staging booked by <session>` | `holder: <session>`, `until: <YYYY-MM-DDTHH:MMZ>` |
| acceptance | `staging_acceptance_label`, `staging-acceptance` | `<rc tag>` | `rc: <tag>`, `opened: <UTC>`, `keys: <keys>`; label `staging_past_sla_label` (`past-sla`) after `staging_sla_hours` (12) |

| Verb | Does | Refuses (exit 1) |
|---|---|---|
| `board.py book staging --until <UTC>` | opens one booking issue for the caller's session (its name in `claude agents`), then syncs | `board.py book: refused: <rc> in acceptance since <UTC>` while an acceptance is open; `… booked by <holder> until <UTC> (issue #<n>)` while another booking holds; an `--until` not in the future; an issue list it cannot read |
| `board.py unbook` | closes the caller's own bookings with `unbooked <UTC> by <session>` | `… <session> holds no open booking` |
| `board.py unbook <rc>` | closes that RC's acceptance with `acceptance closed <UTC> by <caller>` (the acceptance run and the tester call it) | `… no open acceptance for <rc>` |
| `board.py staging` | writes the `staging` block and prints `staging: booked by …`, `staging: <rc> in acceptance since … (#<n>)[, past <h> h]` or `staging: free` | an issue list it cannot read (the last block stays) |

A booking whose `until` passed holds nothing; the RC job closes it with `expired <UTC>`. An
acceptance counts as past its SLA by the label or by its `opened` time. The first sync that sees it
past adds one `todo` news item `ST<issue>` for the coordinator (`staging acceptance <rc> past <h> h`);
the block remembers it per issue number, so a hotfix RC that carries the acceptance over (new title
and `rc:`, same issue and `opened:`) adds none. A booking is order, not security: whoever can write
issues can forge or close one.

## Limits

With the crew's `board.limits_command` set (`scripts/crew.py`), the header carries a load line in place
of the masters counter: how full the machine is against the target its owner set, so that new work
starts only while there is room.

```text
Load 55% of 65% (memory · quota 7d 0.72) · Sessions 14/≈19 · next resets: account 4 Tue 06:00, account 14 Sat 22:00
```

**The target** is a whole number from 0 to 100, one for the machine, in `<state dir>/crew/target.json`
(`$WE_STATE_DIR`, else `~/.claude/we-state`; never a crew's own `state_dir`). weside sets it through an
entry (§ The crew in weside), `board.py load --set <0..100>` at the terminal; without either it is 65.
`scripts/command_center/load_target.py` alone reads and writes the file and owns the rules below.
**Measured** is the larger of two shares of the safe limits, in whole percent: the mean of the memory
samples over `memory_window_s` against `memory_bytes`, and the CPU counter's rise over `cpu_window_s`
against `cpu_share` of `cpu_limit_cores`. There is none before `settle_s` has passed, nor when the last
sample is over 5 minutes old; a counter that fell drops the samples before it.

The states and when new work may start are the table in `load_target.py`'s docstring.

`board.py load` prints one JSON line: `target`, `measured`, `tightest`, `state`, `may_start`, `gap`
(`warming_up`, `stale`, `not_measured`), `age_s`, and `memory_now`, the memory of the last sample alone.
`target` is null on a machine that takes none. `--set` writes the target first.

**Every `we-worker` start obeys it**, from any session and any repo of the machine
(`scripts/worker_launch.py` `load_row`, one condition of its room rule): while new work may not start,
`we-worker` puts the start into its lane's queue and says target, measured value and until when it waits
there; it begins once the measured load is below the target, and at the queue's deadline its starter
reads that nothing started. What runs goes on. Without a measurement the start goes on under the memory
rule with one warning, so a broken reading never stops the crew; a target of 0 holds without one, and a
`target.json` that cannot be read holds nothing. The check reads the last result in the folder of
`target.json` and measures nothing itself: a crew with a `state_dir` of its own keeps its result
elsewhere, and of two crews that share the folder the last result counts. A `launch.worker` template
that starts `claude` without `we-worker` is not held. `we-worker start-now` passes it on the owner's
word or an approved standing exception: the starter's frame then carries `⚠ started past the limit: <workers>` until they end (the live
column). Companions and masters are not held.

A command that prints no `pod.safe` means the crew has no target: the line shows the larger of two
ratios instead, `Load 0.72 (quota 7d 0.72 · machine 0.58)`, the **quota** (its burn until the resets over
the headroom left; `window` names the window that binds) and the **machine** (the sessions' memory over the
usable memory). A part whose reading is missing or older than an hour shows `?` with its reason or age,
and the load `?` with it; a failed command shows `Load ? (limits unread)`, never the older value.

`hooks/board/limits.py` runs the command in the crew's repo (15 s timeout). Without the setting no
process runs and the header stays as it is. The command prints one JSON object with the parts `quota`,
`pod` and `resets`; a field `limits.py` does not know is dropped:

| Field | In | Value |
|---|---|---|
| `ratio` | `quota`, `pod` | the part's load normalised to 1, null when unknown |
| `age_s` | `quota`, `pod` | the age of the reading in seconds |
| `why` | `quota`, `pod` | why the ratio is null, in free text; it stays on the machine |
| `code` | `quota`, `pod` | optional: why the ratio is null: `not_measured`, `warming_up` (the use is measured for too short a time), `stale`, `failed`; anything else counts as `not_measured` |
| `window` | `quota` | the window that binds: `5h`, `7d` |
| `sessions`, `max_sessions` | `pod` | the running sessions, and how many the usable memory holds |
| `memory_used_bytes`, `memory_usable_bytes`, `memory_reserved_bytes` | `pod` | optional: the bytes behind the ratio, and what is kept free of sessions |
| `cpu_limit_cores`, `cpu_usage_usec` | `pod` | optional: the CPU's limit in cores, and its counter of used microseconds. The mean between two readings is made by `limits.py` |
| `anon_bytes` | `pod` | optional: the memory of this moment that cannot be given back |
| `safe` | `pod` | optional, and with it the crew has a target: `memory_bytes`, `cpu_share` (above 0, up to 1), `memory_window_s`, `cpu_window_s`, `settle_s` |
| `name`, `at` | each of the list `resets` | the next quota resets, `at` an ISO time |

A value the command could not read is left out, never 0.

**One measurement for every caller.** The result, a failure too, lies in `<state dir>/crew/measured.json`
(mode 600) and is given back while it is younger than a minute, so however many boards are open, and
with the collector beside them (§ The crew in weside), the command runs once a minute. While one caller
measures (`measured.lock`), another one gets the last result with its age and does not wait; before the
first result ever that is `Load ? (limits unread)`. Beside the command `limits.py` reads the accounts
and their switch points from claude-swap's own store; no call of it renews a token.

## The live column

Every minute `hooks/board/probe.py` runs `claude agents --json` and reads, per running session, only the
facts a verdict needs: busy, waiting, blocked, idle or gone; the `WE_ROLE` environment variable as
`master`, `worker` or `other`; the claude-swap profile's folder name from `CLAUDE_CONFIG_DIR`; and the
newest permission mode in the session's transcript. Of a process's environment it looks at those two
keys alone and prints neither value as read. A session's running workers that `we-worker start-now`
started past the limit, listed over every claude-swap profile, come from the launcher's log
(`launched.jsonl`, `over_limit`), whichever repo they work in. A session that runs but is not on the
board is named in one warning line below the board, `⚠ Live, not on the board: <names>`, outside the **+
N idle/other** fold, so a session that never wrote its line shows. In a repo with a crew the column
lists only that crew's sessions (`probe.py --crew`: a session whose `cwd` resolves to the same crew
file); one whose `cwd` cannot be read stays, marked unknown. The answer deliverer matches the board's
`updated_by` against this list, so it acts only in its own crew.

The second `●` in a master's title is the start mode, with the permission mode as its label; a
worker's line shows the lamp alone. A red or yellow lamp names its reason on the next line:

| Lamp | When |
|---|---|
| red | with `masterProfile` set: a master without `WE_ROLE=master`, or a worker inside that profile |
| yellow | the permission mode differs from the one most running sessions use |
| green | none of the above |

`masterProfile` is a plugin option naming the account folder master sessions run in, with or
without claude-swap's number (`me_example.com` matches `3-me_example.com`); a master runs there pinned or
outside it on the global login (`/we:pin`). Left empty, the two
red rules are off and only the yellow one holds.

## Several humans

A crew with `humans` (`scripts/crew.py` § Humans) spans several machines: each human runs
`wclaude --start` with their own sessions, and the machines share only the repo, the ticketing
system and chat. The ticket is the bus between them; chat only wakes a human. Each verb below reads
this session's human (`WE_HUMAN`, else `git config user.email`) and names callers `<role>@<human>`.
With `board.ticketing: jira` no verb reads the ticketing system itself: a first run prints the reads
as `carry:` (`{"op": "search", "state", "jql"}`, `{"op": "read", "key", "fields"}`), the session runs
them with its ticketing tool and hands the results back with `--input FILE`:

```json
{"hits": {"selected": ["PROJ-12", {"key": "PROJ-13", "changed": "2026-11-10T09:12:00.000+0000"}]},
 "tickets": {"PROJ-20": {"status": "In Progress", "labels": ["question-bob"],
                         "comments": [{"author": "bob@example.com", "body": "accept · go", "created": "…"}]}}}
```

Give `changed` with every hit when the tool has it: a hit
without it signals again only a whole `jql_window` after the last signal of its key and state.

**Owners.** In a crew with `humans` every move reads the ticket's status first (the `read` carry
above with `jira`): each machine keeps its own transitions log, so the status is the one state all
share. Only a human who owns the state a story leaves (`owns_states`; several humans may own one
state) moves it on; a refusal out of a running state (In Progress and later, `crew.RUNNING_STATES`)
names the question to its owner, `board.py ask --to <owner>`, instead of the move. A status no
`board.states` entry maps (a Jira "Blocked") has no known owner: with a ticketing system the move is
refused, never decided by the local row; a `tickets` entry without `status` is refused as a form
error. With an owner of `in_test`, Done comes only from In Test. A ticket that already stands at the
target (a session moved it first), or past Selected when `select` comes late, gets its row and no
transition (`ticket already <state>: no transition`), and no owner is asked: the ticket leaves no state; `select` then comments that the ticket stays.
`board.select_unlabel` names labels `select` removes in its carry (an owner's release label).

| Verb | What it does | Refusal |
|---|---|---|
| `select <KEY> [--input FILE]` | as § Moves; in a crew with `humans` the caller must hold `roles.product` on the machine of a human who runs `product` (group `role`) and own the state it leaves (group `owner`), and the plan must be on `risk.rules_from` (group `plan on main`, every crew); after the transition it comments `selected by <role>@<human>, plan <blob>, panel ready-<KEY>` | `board.py select <KEY>: refused (role\|owner\|plan on main\|…)`; an unknown human is refused, never written as `unknown` |
| `move <KEY> <state> [--input FILE]` | as § Moves, after the owner rule above | `board.py move <KEY> <state>: refused: <KEY> is <state>, owned by <human>; …` |
| `signals [--input FILE]` | refused while `board.jql_scope` is unset (a query without it reads every project); for each `board.signals` entry `{state, role, jql_window}` whose role this human runs: the search `[<jql_scope> AND ]status changed to "<status>" after -<jql_window>`; each hit is one `todo` news item `S<n>` with `for` the role and `key`, once per key, state and `changed` (`board-signals.jsonl`); then the replies to this board's open `ask --to` questions (below) | — |
| `claim <KEY> [--release] [--input FILE]` | the comment `claim <role>@<human> <session>` (or `release …`) on the ticket and a line in `board-claims.jsonl`; a claim lives `board.claim_hours` (default 4) from its comment, until the same role, human and session releases it; only a claim on a comment's first line counts, from the account of the human it names or one of `board.shared_accounts` | `board.py claim <KEY>: refused: claimed by <role>@<human> (<session>) at <ts>, live for <n> h`, when another claimant (role, human or session) holds a live claim on the ticket or in the local claims |
| `inbox [--input FILE]` | the search `[<jql_scope> AND ]labels = "<question label>-<me>"`: every ticket that holds an open question to this session's human | — |
| `reply <KEY> <accept\|deny\|followup\|update> [--text T]` | the answer of this session's human on the ticket: the comment `<role>@<human> <kind> · <T>`, then this human's question label off (`{"op": "unlabel", "key", "remove"}`); another human's question stays theirs | an unknown human |
| `withdraw <Q> [--for <Q2>] [--reason T]`, `supersede <Q> --by <Q2> [--reason T]` | the asker (its session name, matched in any case; a nameless `unknown` never matches) or the coordinator takes its own open question off the board: a `withdrawn` or `superseded` line (with `by`, or `for` when it gave way to `<Q2>`) in `board-questions.jsonl`; a question asked with `--to` also gets the comment `<Q> withdrawn` (or `superseded by <Q2>`) and loses its label | another session's question, an id the board and its logs never had (an id already off the queue is no refusal: `<Q>: nothing to withdraw, it is off the queue (<status>, …)`, exit 0; the status is `question_status`, the one definition of open that `show` and the pane share), `--by` naming no other open question; a refused `supersede` of `<Q>` also names each session that withdrew its own question for `<Q>` (`--for`, or `<Q>` in its reason): the caller tells them, since their option is on no board |
| `ask … [--input FILE]` | a `merge-go` in a crew with `humans` reads the ticket's status first | `board.py ask: refused: <KEY> is <status> on the ticket` when it is On Hold; refused too for a status no `board.states` entry maps |
| `ask … --to <human>` | as § Questions and decisions (the cold reader included), for a human on another machine: the item keeps `to` and `label`, the carry is the comment `<question_label> <labels.to> <Name> · <ask> · <labels.recommendation>: <recommendation>` and the label `<question_label lowercased>-<human>`; `--to` naming this session's own human is a plain `ask` | `--to` naming no human of the crew, or a `--key` that is a plan slug |

**Replies.** `signals` reads the ticket of each open question this board sent with `--to`: a comment
created after the question whose `author` is one of that human's accounts (`humans.<slug>.email` or
`account_id`, never the display name: anyone can name themselves Bob), or whose first word is
`<role>@<human>` from that human's account or one of `board.shared_accounts` (accounts several humans
write from), is a reply; another human with the same role never answers for them, and the question
comment itself is never one. Its first word, in any case,
when it is one of `accept`, `deny`, `followup`, `update`, is the answer kind, else `followup`; the reply's text is the `quote`. It lands as an answer
line with `via: ticket`, and the deliverer carries it to the asker like a press (§ Delivery); each
reply once. The label taken off without a reply is the answer `update` (is the question still
current?). `board.py reply` writes the answer and takes the label off in one carry. An Accept, Deny
or Withdraw closes the question: `signals` reads its ticket no more, and a later comment there
answers nothing. A claim comment counts only from the account of the human it names or a shared
account, the local claims always.

## The crew in weside

Optional, and off until the crew's main repo names a circle (`.weside/config.json` `weside.circle_id`,
question 9 of `/we:setup`; `scripts/crew_circle.py`). Then two processes
without a model keep the crew on the weside board of that circle: the plugin's **collector**
(`scripts/command_center/crew_document.py loop`) writes one document per circle, and the
**carrier** of the `weside` CLI sends it and brings weside's board and its entries back. One
background program keeps both alive, `weside crew service` (below); while it does not run, nothing
leaves the machine. Neither calls the other's code: these files are the seam. All lie in
`<state dir>/crew/`, mode 600, each replaced whole through a temp file and a rename, so a reader
never sees half of one.

| File | Written by | Holds |
|---|---|---|
| `<circle id>.json` | the collector | the crew document, always the whole state |
| `<circle id>.weside.json` | the carrier | weside's board as last read, and whether weside can be reached |
| `<circle id>.entries/<entry id>.json` | the carrier | one entry from weside as it came, with `document_id` and the board's `moved_at` as the carrier knew them; `target` and `text` are there also when null |
| `<circle id>.entries/<entry id>.result.json` | the collector (`crew_answers.py`) | `result`, `at`, `detail`, and of a wish refused as `moved_meanwhile` the state as `detail_state`; the carrier sends it and deletes both files once weside confirmed it |
| `<circle id>.answers/<answer id>.json` | `crew_terminal_answers.py`, for a press in the board pane or `board.py answer W<n>` | the owner's answer to a companion's question; the carrier sends it and deletes it once weside took it |
| `<circle id>.answers/<answer id>.outcome.json` | the carrier | why an answer did not count; it discards the answer beside it and deletes this file later itself |
| `<circle id>.answers.lock` | `crew_terminal_answers.py` | held (`flock`) while an answer is laid down, so two presses are one answer |
| `target.json`, `target.lock` | `load_target.py`, for an entry of weside or `board.py load --set` | the load target of the machine (§ Limits); it lies in the machine's state directory, also where the crew names its own |
| `<circle id>.runs/<entry id>.json` | the collector (`crew_commands.py`) | one run of a command or a state request: its start mark, then how far it got. Beside it `.replies` (`board.py command-reply`) and, of an update, `.lock`, `.log` (what the tools printed) and `.update` (the outcome). All stay on the machine and go after 30 days. The run of a message lies there too, without its text; beside it `.message`, the text once the session fetched it, which goes at the message's deadline |
| `<circle id>.wishes/<entry id>.json` | the helper of a wish (`crew_wishes.py`) | its start mark, how far it got and its result; never what wakes a parked item. It stays on the machine and goes after 30 days |
| `wish-access.json` | that helper; the collector only while none runs | whether the machine can write to the ticketing system: `checked_at`, `worked_at`, `gap`, `since`, `started`, `fault` |
| `wishes.lock` | the helper | held (`flock`) while one runs, so there is one at a time |
| `messages.lock` | the collector and `board.py message` | held (`flock`) for the moment in which one of them writes a message's result, so that it lapses or is fetched, never both |
| `<circle id>.entries/stopped/` | the carrier | entries a move of the board ended; nobody applies them. Of a message only the id stays |
| `profiles.last` | the collector | the sessions each claude-swap profile listed last; it stays on the machine |
| `measured.json`, `measured.lock` | `hooks/board/limits.py`, for the collector or an open `/board` | the last measurement of the load (§ Limits), and the lock of the one that measures; older versions still write `load.json` beside it, which nothing here reads |
| `sessions/<session id>.json` | each session's start (`hooks/events_on_start.py`) in a repo with a circle | `role`, `companion`: what it was started as, for a system without `/proc`, where no other process can read it. It stays on the machine, and the collector drops it once the session is gone |
| `collector.lock` | the collector | held (`flock`) while it runs, one per machine |

**The service.** `/we:setup` installs it when a person picks a circle, and nothing else does: no hook,
no session start, no circle that came with the repo (`scripts/crew_circle.py install`). It registers the
main checkout, the state directory and one command, `~/.local/bin/we-crew-collector <main checkout>`,
and starts with the machine where the system allows it. `weside crew service status` says whether it runs
and weside takes what it sends, and for each fault what to do; `stop`, `start`, `uninstall` and `log` are beside it.

- **Exit codes** of `we-crew-collector`, all the service knows of the plugin. 0: the installed plugin or
  the state directory changed, start it again at once. 78: the plugin is missing or below the version the
  script names; the service ends the carriers too, so nothing an outdated collector wrote is sent. Any
  other: again after 10 to 240 s.
- **A carrier** starts for a document written since the collector was started and ends when the
  document is five minutes old: the file's modification time counts, never `revision`.
- **Detached programs.** The service starts each program in a process group of its own and `stop` ends the
  whole group. What has to outlive the collector therefore gets a session of its own
  (`start_new_session`): a coordinator, an update run, a measurement of the load, the crew's event poller.
  They go on after a `stop` and send nothing to weside. Everything else the collector starts must
  not detach itself, or a stop would leave it behind.

**Which repos.** The main repo is the one with `.weside/crew.json`; its `repos` lists the crew's others
as `owner/repo`. The work of the main repo and of every listed one goes into the main repo's circle,
from any checkout or worktree, found by its `origin`, which lies on the main repo's host: the same
`owner/repo` on another host, or behind an ssh alias, is no repo of the crew. A session in a folder inside
a listed repo counts to that repo, also when git ignores the folder. A repo in no list sends nothing, whatever its own
config names. `<state dir>/crews.json` holds the paths of the main checkouts of this machine. A
session's start in a main repo and the collector enter them, and that start drops the folders
that are gone and the repos whose crew file is neither in the working tree nor on origin's default
branch: those have no crew any more. While a listed main repo there cannot be read, or two list the same repo, nobody can tell whose the work is:
nothing new of a listed repo is sent and what was sent stays (`scripts/crew_lookup.py`). A question
already there still closes, also when the folder it was asked in is gone: that it is answered or
withdrawn, the verdict and the time are sent, the words of the answer are not.

A crew whose other repos still name it in their config moves over in three steps: put each repo's
`owner/repo` into the main repo's `repos` on its default branch, start a session in the main repo once, delete
`crew` and `weside.circle_id` from the other repos' `.weside/config.json`. Neither is read there any more, and
`flow.repos` nowhere. The workers' rights and the start mode (`launch.allow_bypass`, `launch.worker_mode`)
of a listed repo hold once its entry is on the main repo's default branch; until then the defaults do. `repos` also names the repos whose pull requests the command centre reads.

**The document.** `schema_version` (1), `document_id`, `revision`, `sources`, `items`, `members`,
`settings`, `without_circle`, `load`, `commands`, `message_to`, `command_reach`.

- `document_id`: this machine's id, one line in `~/.weside/crew/document_id` (8 to 64 characters
  `A-Z a-z 0-9 _ -`), made once and read anew for every document, so the CLI may replace that file
  when the board moves here. A file that cannot be read stops the collector's writing; it never
  makes a second id.
- `revision`: a number that rises by one with every change of the content. A document that differs
  only in a source's `collected_at`, in the load and its two sources, or in `commands`, keeps it. It is not the number of a batch to weside, which the
  carrier counts itself. It starts again at 1 when the document was lost.
- `sources`: name → `collected_at` (when it was last read, null: never), `every_s`, `read`, `gap`
  (`failed`, `stale`, `missing` or null; of `work_item_writes` `locked`, `refused`, `unreachable`). The items of a source with `read: false` stand there as last
  read. Two gaps stand beside `read: true`: `warming_up` on a part of the load (below) and
  `awaiting_verdict` on `main`, whose tests have no result yet; there is no red row then, and it is not
  green either. A source with `read: true` and no items has none any more.
- `items`: `kind`, `key`, `source`, `written_at` (when the value last changed), `facts`, `text`. The
  kinds are `session`, `member_state`, `work_item`, `change_request`, `open_end`, `question`, `brief`; their
  fields are `FACTS` and `TEXT` in `crew_document.py`, every one there, null where not known. One
  exception: a `work_item` carries `facts.due` (`YYYY-MM-DD`) only where its ticket has a due date, and is
  without the field otherwise; the carrier leaves it out for a weside that does not take it yet.
- A question's `key` is the `uid` of its `posted` line in `board-questions.jsonl`; for a question from
  before the log had one, a hash of its number and time (`crew_document.py` `question_key`). Who
  applies an answer finds the question by computing the same key over the log's lines. No crew id
  and no address is part of it.
- A question also says what became of its answer, from weside or the terminal alike: `answer` (the one
  that closed it, else the last: `accept`, `deny`, `followup`, `update`, `withdraw`, `pr_merged`,
  `pr_closed`, in an older log `stale_head`), `answered_at`, `answered_via` (`board`, `chat`, `ticket`, `weside`; null
  where `board.py close-merged` closed it and nobody answered), the
  owner's words as `answer_text`, and the session that has it: `delivered_to` (null where that session's
  name stays on the machine), `delivered_as` (`asker`, `starter`, `route`), `delivered_at`.
- `members`: `key`, `name`, `running` and `order_reach` of each member of the crew file; missing when that file could
  not be read, which is not the same as empty. `running` is true when the member's session stands in
  the document, false only when the sessions of every profile were read and none that lives is that
  member's, else null: a listing was not read or not whole, a second session is called `<name> (2)`, or a session of the member lives where the document may
  not name it. `order_reach` says whose backlog the member's companion may order in weside: `all` for
  the holders of the roles `product` and `coordinator`, else the member's `components`, an empty list for
  none. `may_wish`, only where this machine carries wishes out (below): act → `all` or the components whose
  items the member's companion may wish it for; a member that may wish nothing is without it. `ask_state`
  says whether the member's session can be asked for its state now: `yes`, or `not_running`, `parked`,
  `no_channel`; null while nobody can tell whether one runs, which is not the same as missing: an older
  plugin cannot be asked. The carrier leaves each of the four out for a weside that does not take it yet.
- `settings`: `work_item_url` and `change_word` from the crew's `board` block.
- A session under a claude-swap profile stands there like every other, once. While its profile cannot be
  read it stays as last read. A parked session waits for nobody but through an open question of its own.
- `without_circle`: how many live sessions of the machine belong to no crew with a circle. They stand nowhere else.
- `load`: how full the machine and the accounts are, as last measured; the fields below. It stands in the
  document of the circle the crew's own repo names and is null in every other one, and null without a
  limits command. The collector starts the measurement beside the writing and never waits for it.
- `commands`: what the machine offers the circle now, in its order: `name`, `options`, `reaches` (how many
  sessions it would reach now), `answered_by` (`line`, `reply`, `versions`, null). Empty in a circle that no
  repo of the crew names; missing when the crew file could not be read.
- `command_reach`: entry id → `sessions` (`id`, `name`, `workers`, `arrived_at`, `missed`, `reply`) and
  `versions` (`name`, `before`, `after`, `failed`), of every run that is open or ended within the hour. A
  message stands there too, both lists empty, with `state` `starting` while the coordinator's window opens.
- `message_to`: `name` of the coordinator, who gets the owner's messages, null where nobody does: another
  circle than the crew's own, no `events:` block, no such role, or a human of this machine who does not run
  it. Missing, like `commands`, when the crew file could not be read.

| Part of `load` | Fields, each null where not known |
|---|---|
| itself | `value` (the larger ratio, null while one is null), `bound_by` (`machine`, `accounts`), `machine`, `accounts`; only with a target: `target_percent` (there also while the machine is null) and `state` (§ Limits; null with `machine`) |
| `machine` | `ratio`, `memory_used_bytes`, `memory_usable_bytes`, `memory_reserved_bytes`, `cpu_used_cores`, `cpu_limit_cores`, `cpu_gap` (why there is no `cpu_used_cores`: `first_reading`, `counter_reset`, `not_read`), `sessions`, `sessions_max`; only with a target: `safe`: `percent`, `tightest` (`memory`, `cpu`), `window_minutes`, `memory` and `cpu` each with `percent`, `used`, `limit` (bytes, cores) |
| `accounts` | `ratio`, `window_hours` (the window that binds), `items`: `number`, `active`, `enabled`, `measured_at`, `windows`: `hours` (5, 168), `used_percent`, `resets_at`, `line_percent` (the switch point) |

The load's age and gap stand at two sources, `load_machine` (`every_s` 120) and `load_accounts` (`every_s`
600, `collected_at` = the oldest reading of an enabled account). Their `gap` is a `code` of § Limits. A
part whose source has `read: false` is null; `warming_up` is the one gap of the load with `read: true`, and only the
ratio is null then. `accounts` needs claude-swap: where its accounts cannot be read, `load_accounts` is
`failed` and `accounts` and `value` are null, also with a `quota.ratio` printed, because the source's age is
that of the accounts; the `/board` header still shows the quota. An account held out of use whose reading is over an hour old has no `windows`. A
crew file that cannot be read keeps the last load, both sources `failed`. A number no reading has is
null (`RATIO_MAX` and its neighbours in `crew_document.py`), and at most 50 accounts with 4 windows each go out.

What stays on the machine: an account's alias, address, plan and state, paths, host names, a session's
directory, model and plugin version, an error's own words (stderr of the collector), and the title of
anything labelled `security`. The one path that leaves is what a line of the brief names as its source (`written_from`).

**The brief** is the kind `brief`, from the source `brief`, only where the crew file names a file in
`files.brief`: facts `topic` (`roles`, `decides`, `question_path`, `order`), `member` (null: for
all), `line_no`, `written_from`; text `line`; `written_at` is the day the line was written. It goes
into the document of the crew file's circle alone. The file lies inside the repo that holds the crew
file, at most 32 KiB, one line a sentence under `## decides`, `## question_path` or `## order`:

```
- <member>: <sentence> (<source>, <YYYY-MM-DD>)
```

Without `<member>:` the line is for all; a sentence for all does not start with `word:`, which reads as a
member. A line without source or date, under another heading or for
no member stays on the machine. The `roles` lines come from the crew file, dated by its last commit.
A file that cannot be read is the gap `missing` or `failed` with no line of it in the document.
`scripts/command_center/crew_brief.py` prints what is wrong or old: a line older than seven days, or
one whose source, a file of the repo, was committed after it.

Six kinds of entry from outside take effect here, `answer`, `load_target`, `command`, `message`, `state_request` and `wish`; any
other is `refused`.

**The owner's answer from weside** is an entry of kind `answer`. The collector's loop looks every two seconds and applies it as a click on the board (§ Where
an answer takes effect); the document with the outcome follows within seconds. An entry holds these
names and no other:

| Name | Value |
|---|---|
| `entry_id`, `kind`, `created_at` | the file's name, `answer`, when the owner answered |
| `target` | `{"kind": "question", "key": <the question's key>}` |
| `answer` | `accept`, `deny`, `followup` or `update` |
| `text` | the owner's message, at most 4,000 characters, or null |
| `answered_from`, `client_answer_id` | `app`, `cli` or `companion` (the owner told a companion in weside, which passed the words on), all of the same effect; weside's own string |
| `author` | `{"role": "creator"}`, and with `answered_from: companion` the companion's name as `through`; only that name is read |
| `expires_at` | null: an answer counts a day late too; any other value refuses the entry |
| `document_id`, `moved_at` | from the carrier; an entry under another `document_id` is left alone |

| `result` | `detail` | When |
|---|---|---|
| `applied` | null, or `already_merged` | it took effect; the change request was merged before, nothing is left to do |
| `stale_head` | null | only for an entry an older version answered so; a newer head no longer refuses a yes |
| `superseded` | null | the question was closed first |
| `refused` | `question_unknown`, `unreadable` | the document of the entry's own circle holds no question with that key; an unknown kind, name or value, or a longer text. Nothing changed; stderr of the collector names the kind or the name |

No result yet: the board, its question log or the circle's document cannot be read, the state of the
change request cannot, or the go comment it owes is not posted. Each is tried again after a minute, the
comment after ever longer waits; after about an hour the result goes out without it, since the answer took
effect at the first try.

**A companion's wish to move a work item** is an entry of kind `wish`. A person asks a companion in weside, the
companion wishes it, and the machine moves the ticket by the rules `board.py move` and `select` hold a
session to (`scripts/command_center/crew_wishes.py`; its docstring has the order of the steps and what a
stop at each leaves). Nothing is sent to a session that works on the item. The entry has the envelope of a
command and:

| Name | Value |
|---|---|
| `target` | `{"kind": "work_item", "key": <the ticket's key>}` |
| `act`, `from_state` | the act (below), and the state the item had on the board when it was wished |
| `text` | what wakes a parked item, at most 200 characters; null for every other act |
| `author` | `{"role": "creator", "through": <the companion's name>}`; the name has to be one member's |
| `expires_at`, `expires_in_s` | seven days after it was wished |

| `act` | From | To | Rules |
|---|---|---|---|
| `park` | every state but `on_hold` and `done` | `on_hold` | what wakes it |
| `wake` | `on_hold` | `backlog` | the ticket's own epic is approved and has it on its line |
| `select` | `backlog`, `on_hold` | `selected` | all of `board.py select` |
| `to_backlog` | every state but `backlog`, `on_hold` and `done` | `backlog` | as `wake` |

The holders of `product` and `coordinator` may wish all four for every item, any other member `park` and `wake`
for the items of its `components`, everyone else nothing (`WISH_RIGHTS`). With several humans `select` is
offered to `product` alone, on the machine of a human who runs it: the rule of `board.py select`. Epic plan, story plan and Ready
gate are read from `risk.rules_from` after a fetch, never from the checkout.

The result is `done` (moved, read back, commented; without the comment where the ticketing system
did not take it until the wish's time was over), `expired` (never carried out in its seven days) or `refused`:

| `detail` of a refused wish | When |
|---|---|
| `moved_meanwhile` | the ticket no longer stood where the wish began; `detail_state` says where it stands |
| `role_may_not` | the member may not wish this act for this item, or its role may not select |
| `author_unknown` | no member has the companion's name, or two have |
| `unknown_item` | the ticketing system has no such ticket, or it is no key of this crew's project |
| `trigger_missing` | a park without what wakes it |
| `epic_missing` | the ticket has no epic |
| `epic_not_approved` | no one approved epic plan names the ticket's epic |
| `not_on_the_line` | the epic's `line:` does not hold the ticket |
| `plan_missing` | the story plan is not merged |
| `plan_not_ready` | the Ready gate fails |
| `risk_unknown` | the plan's tier cannot be computed |
| `review_missing` | the Ready panel's verdict is not green |
| `other_owner` | another person owns the state the ticket leaves |
| `not_possible_there` | the ticketing system has no such step from there, or both states share one ticket status |
| `unreadable` | an unknown name or value |

**The access for it.** The machine carries wishes out only where a person has laid down
`~/.weside/crew/ticket-access.json`, mode 600, in a folder only that person writes. It is a list with
one object a crew and holds no secret:

```json
[
  {
    "folder": "/home/user/app",
    "address": "https://acme.atlassian.net",
    "account": "bot@example.com",
    "command": ["vault", "run", "--"],
    "variable": "TICKET_TOKEN"
  }
]
```

`folder` is the crew's main checkout as a real path. `command` starts the helper that writes to the ticketing system and
gives it the token in the environment as `variable`; the collector never has it. The address is https
on `atlassian.net` and nothing else. The access needs to read, move and comment in the project
(`ticketing.project_key` of `.weside/config.json`). `scripts/ticket_rest.py` has no other call: none that deletes a ticket or changes a field.

Every five minutes, and with each wish, the access is tried. Once it has worked, the document has
the source `work_item_writes` and each member's `may_wish`. A gap after that keeps both and makes wishes wait, with no result:
`locked` (the command gave no token, e.g. a vault nobody opened since the restart), `refused` (the
ticketing system turns the access down, a right is missing, or the config names no project), `unreachable` (no answer). Once it works again the
wishes go on by themselves. Without the file there is no offer.

**The carrier's file** `<circle id>.weside.json`, which `weside_view.py` reads for the command centre:

```json
{
  "schema_version": 1,
  "read_at": "2026-01-02T10:00:00Z",
  "reachable": true,
  "reason": null,
  "state": { "cursor": "…", "board": {}, "sources": {}, "items": [] },
  "changes": []
}
```

- `read_at`: when weside last confirmed what stands here (an answer or a heartbeat with this cursor),
  UTC. The carrier writes the file with every heartbeat, so an old `read_at` means that it is gone.
- `sent_at`: when weside last confirmed a batch or a heartbeat, null: never, and absent from an older
  CLI. It stays young while weside refuses the content, so it is read beside `reason`.
- `reachable`: whether the last contact worked; true also with the reasons `refused` and `version`,
  since weside answers then and only takes nothing. `false` keeps `read_at`, `state` and `changes` of the
  last good one.
- `reason`: null, or `{"code": …, "text": …, "moved_at": …}` with a code of the closed list below.
  With a reason the command centre shows this machine only. It has its own words for each code
  (`weside_view.py` `AT_THE_END`, `OWN_LINE`; for `login` the same words at a session's start, `hooks/events_on_start.py`) and takes a code it does not know as no reason; `text` is for whoever
  reads the file, one sentence without a token, a path or an answer's body, and is not shown.

  | Code | When | Further fields |
  |---|---|---|
  | `network` | no connection: name, route, TLS | |
  | `no_answer` | connected, no answer in time | |
  | `server` | a 5xx, a 429, or an answer no other code fits | |
  | `login` | the login is revoked or missing | |
  | `second_factor` | the account's second factor stands in the way | |
  | `no_circle` | the circle is gone, not this person's, or the default one, which takes no board | |
  | `other_account` | another account is signed in than when the service was installed; the carrier sends nothing for it | |
  | `other_machine` | the board belongs to another machine | `moved_at`: when it moved, UTC, or null |
  | `no_document` | there is no crew document of this circle: never written, or deleted. The carrier sends nothing, closes its stream and takes no entry until there is one | |
  | `refused` | weside refused a batch for its content | |
  | `version` | a crew document of a version the carrier does not know | `found`, `known`: numbers |

- `state`: the body of `GET /api/v2/crew/{circle_id}/state` as it came, brought up to date with the
  changes after it. `board: null` in it means that nothing was sent to this circle yet.
- `changes`: the rows of kind `session` and `carrier` of the last 24 hours as `GET
  …/changes` gives them, oldest first: the terminal draws its lanes from `key`, `before`, `after`, `written_at`
  and, for a silence (kind `carrier`), `after.silent_from` and `after.silent_until`.
- Every text in it comes from outside: a reader strips control characters before it prints one. A
  reader that meets another `schema_version` shows the local state and says so.

**What a companion entered in weside** stands in the same file as items without a machine behind them:
`question` with `origin: weside` and a number of its own, `W<n>`, `note`, `own_state`, `column_order` and `mark`.
The command centre (questions with the owner, the rest under **From weside**), the board pane and `board.py show`
(`W<n>`; a ticket key or a session's name for the `notes` there) all take them from
`scripts/command_center/crew_terminal_answers.py`: its one filter drops control characters, escape
sequences and invisible characters from every string, and it words every line. A note always reads `Note
from <companion>`, and no session is woken for one. A question's title is that of its work item on the
board; withheld on either, only the key shows. They stand there also while the command centre shows this
machine only.

**An answer to a companion's question** never goes into `board-answers.jsonl`. The board pane gives it with
the card's buttons, for the version the card shows; a session writes back what the owner said in its chat with

```bash
python3 <plugin>/scripts/board.py answer W12 accept --session lead --via chat --seen <written_at>
```

where `--seen` is the `written_at` that `board.py show W12` printed. Accept and Deny need it: with an older one, or
none, nothing is written, and the refusal names no newer version, so the question is read first. The file, written
whole through a temp file and a rename, mode 600 in a folder of mode 700:

| Name | Value |
|---|---|
| `client_answer_id` | the file's name, a UUID; weside counts it once |
| `question_key`, `question_id`, `companion_name` | the question's `key`, its `W<n>`, and the name for the sentences |
| `kind`, `text` | `accept`, `deny`, `followup` or `update`; the owner's words, at most 4,000 characters, or null |
| `question_written_at` | the question's `written_at` as it was shown; null where a Follow-up or Update came without one |
| `seen_answer` | null: the carrier's file says nothing of answers, so weside compares none |
| `answered_at` | when it was given, with its zone; answers to one question rise by at least a millisecond |

While an Accept or Deny waits to be sent, the question takes no other answer: another kind is refused and
says which one waits. The same answer again counts once. An answer cannot be taken back. What became of it is a sentence at the question, or above the list,
with the number in front, once the question is closed, read anew from these files each time; one that comes hours later stands there
also in a pane that was closed meanwhile:

| Outcome | Sentence |
|---|---|
| `changed` | the answer does not count yet; the question's new words stand right below |
| `superseded` with `answered_from: app` | the app's answer counts; from elsewhere none, the board shows it |
| `withdrawn` | the companion took the question back |
| `refused`, `reason` `signed_out` or `second_factor` | give the answer in the app; with `signed_out` also how to sign in again |
| `refused` with another reason | look in the app whether the question is still open |
| none, and `reachable` is false | the answer is kept and sent later; none with the reason `other_account` |

A sentence of `changed` or `refused` goes with a later answer to the same question: while that one waits it is
hidden, and the carrier deletes the outcome before it sends that answer. An outcome that cannot be
read says nothing, and its answer counts as over.

**The load target from weside** is an entry of kind `load_target` (§ Limits), applied by the same loop:

| Name | Value |
|---|---|
| `entry_id`, `kind`, `created_at` | the file's name, `load_target`, when the target was set; it rises from one target to the next |
| `percent` | a whole number from 0 to 100 |
| `age_ms` | the milliseconds since it was set, at the hand-over |
| `client_entry_id` | weside's own string |
| `target`, `text`, `expires_at` | null: it never lapses |
| `author`, `document_id`, `moved_at` | as for an answer; `author` is not read |

| `result` | `detail` | When |
|---|---|---|
| `applied` | null | the file holds it and the circle's document carries the file's target |
| `superseded` | null | not newer than the last applied one, or older than a value set at the terminal |
| `refused` | `unreadable` | an unknown or missing name, or a value outside the above |
| `refused` | null | the entry is for another circle than the crew's own (or the crew's repo names none), or the crew takes no target (no limits command, or it prints no `pod.safe`); the file is not written |

No result yet, tried again after a minute: the crew's circle cannot be read, or nobody can tell whether
it takes a target (not measured yet, or the command fails and never told). While the document does not
carry the target yet, there is no result either; that is looked at again on every turn.

**A command from weside** is an entry of kind `command`: a name and at most one choice of the table in
`scripts/command_center/crew_commands.py`, nothing else. The lines the sessions read are fixed text
(`event_routes.py` `command_line`), and each says that a command is no approval.

| Name | Choice | Goes to | Over when each session | At most |
|---|---|---|---|---|
| `state` | none | all | wrote its board line (a member: its state text) after it arrived | 10 min |
| `resume` | none | those not at work: the coordinator, then the masters, then the others, three every 30 seconds | has it | 10 min |
| `maintenance` | `10`, `30`, `60` minutes, from the tap | all | has it | 10 min |
| `prepare_restart` | none | all | replied `ready` | 30 min |
| `retro` | `waits`, `drop`, `unwritten` | all; at the end the `hr` session once, else the coordinator to wake it | replied a number | 50 min |
| `update` | none | no session; only in the circle of the crew's own repo | (its process ended) | 10 min |

"All" are the companions and masters of the circle's document; a worker's master answers for it. The
first five need the crew's `events:` block, whose channel carries them (`event_poller.py` § Orders);
`update` needs `commands.update`.

| Name | Value |
|---|---|
| `entry_id`, `kind`, `created_at`, `expires_at` | the file's name, `command`, the tap, ten minutes later, by weside's clock |
| `command`, `option` | of the table; `option` null where it has none |
| `client_command_id` | a UUID |
| `expires_in_s` | the seconds left at the hand-over, 0 to 600, counted on from the file's own time |
| `target`, `text` | null |
| `author`, `document_id`, `moved_at` | as for an answer; `author` is not read |

| `result` | `detail` | When |
|---|---|---|
| `done` | null | each session has its last word, or the time is over; `command_reach` says who was not reached (`missed`: `parked`, `no_channel`, `old_version`, `not_delivered`) and who is silent |
| `expired` | null | too late, or nobody can tell: no `expires_in_s` or another value, a file from the future, a maintenance that is over. Nothing ran |
| `refused` | `unreadable` | a name, choice, field or value outside the above. Nothing ran |
| `refused` | `update_unreadable` | the merged state could not be fetched or its crew file not read. Nothing ran |
| `refused` | null | the machine does not offer the command (any more) |
| `unknown` | null | the collector stopped between the start mark and the sending, the update's process died (the run ends once the tool it had started is over, too), or the run's file cannot be read. It is never started again |

No result yet: the circle's document or the crew file cannot be read. When the board moved to another machine, what
has not gone out is withdrawn.

`prepare_restart` and `retro` are answered with `board.py command-reply <entry id>
<ready|nothing|number>`, under the session's own id. A reply within the hour after the end still counts.

**The update** runs `commands.update` of the crew file, per tool `name`, `run` and `version`:

```json
{ "commands": { "update": [ { "name": "app", "run": "app update", "version": "app --version" } ] } }
```

- The lines are read from the merged state (`risk.rules_from`, default: origin's default branch) after a fetch, never from
  the working tree. No shell runs them; a program is absolute or on `PATH`, since one relative to the
  checkout would be whatever branch is there. Where a pipe is needed, `sh -c '…'` is the program.
- They run in the home folder with `HOME`, `PATH` and `LANG` alone, one after the other, in a process
  with a session of its own, since an update ends the collector that started it. When the ten minutes are over the
  running tool's process group is killed; it and those after it count as `failed`.
- `version` prints the version and nothing else: letters, digits, dot, plus, hyphen, at most 32. Any
  other output stays on the machine and no version is shown.

Once a minute the collector also starts the crew's event poller when none runs.

**A message from weside** is an entry of kind `message`: the owner's free text to the coordinator. The
coordinator's session gets one fixed line without a word of it and fetches the text with `board.py message
<entry id>`; only that is `delivered`.

| Name | Value |
|---|---|
| `entry_id`, `kind`, `created_at`, `expires_at` | the file's name, `message`, when it was sent, ten minutes later, by weside's clock |
| `text` | the message, 1 to 4,000 characters |
| `sent_from`, `client_message_id` | `app` or `cli`; a UUID |
| `expires_in_s`, `target`, `author`, `document_id`, `moved_at` | as for a command |

| `result` | `detail` | When |
|---|---|---|
| `delivered` | null | the session fetched the text in time |
| `expired` | null | it did not, or nobody can tell the time left, or the session's window had crashed and its socket takes no connection: that ends the message at once, and the next one starts the coordinator. Nobody gets the text any more |
| `refused` | `unreadable` | a name or value outside the above |
| `refused` | null | the machine takes no message in this circle: the document's `message_to` is null. While it is missing the message waits |
| `unknown` | null | the board moved, or the run's file cannot be read |

- **The verb** gives the text only to the session the line went to (after `/clear` its new id) and only until the
  deadline; until then it gives it again. It prints where the message came from, the text as one JSON
  string of ASCII characters, and what the text is not: a go for a merge, a production release, a
  deletion, money, secrets or a native build. A message sent with the CLI login may come from a session, is never
  quoted as the owner's words and withdraws no question. To a message from the app the session answers once,
  in its companion's own direct chat with the owner in weside.
- **It has to run without a permission prompt**, or a message to a session nobody sits at lapses. The
  plugin adds no rule: a crew whose coordinator starts with prompts allows this script alone in its own
  settings, with the plugin's path written out up to `we/` as the session types it:
  `Bash(python3 /home/user/.claude/plugins/cache/<marketplace>/we/*/scripts/board.py message *)`. A session that waits at another prompt fetches nothing.
- **A coordinator that does not run** is started once per message with `launch.coordinator_window` of the crew
  file, read from the merged state like `commands.update`; without the key nothing is started. "Does not run" needs
  the session listing of every profile; one unread listing means no start. While a window opens (five minutes) no
  second message opens another. The line goes out once the new session's event tail names the role
  `coordinator`; a start that comes to nothing lapses with the message, without a second try.

The command opens a window and returns. It runs in the coordinator's workplace with `HOME`, `PATH` and `LANG`
alone, so a login shell in the window brings the rest; no part of a message is in it:

```json
{ "launch": { "coordinator_window": "sh -c 'tmux has-session -t crew 2>/dev/null || tmux new-session -d -s crew; tmux new-window -d -t crew: \"bash -lic \\\"wclaude --start --role coordinator\\\"\"'" } }
```

**A companion asks for its session's state** with an entry of kind `state_request`. One session gets one fixed line
(`event_routes.py` `state_request_line`), on the way of the commands and with the same start mark, and
writes its state text anew; what it may do on that line: `/we:materialize` § Your weside side. It is no
command: `commands` and `command_reach` do not name it. The entry has no text and no field of its own:

| Name | Value |
|---|---|
| `entry_id`, `kind`, `created_at`, `expires_at` | the file's name, `state_request`, when it was asked, ten minutes later, by weside's clock |
| `target` | `{"kind": "member_state", "key": <the member's key>}`; the member needs no text yet |
| `text` | null |
| `author` | `{"role": "companion"}`; it is not read |
| `expires_in_s`, `document_id`, `moved_at` | as for a command |

The line goes to the one of the member's running sessions that can be reached which wrote the state text last, else
to the most recently active one, within five minutes and within what is left of the ten.

| `result` | `detail` | When |
|---|---|---|
| `arrived` | null | the line is in the session; `at` is when, by this machine's clock, as the text's `written_at` is. Nothing here waits for the text |
| `not_reached` | `not_running`, `parked`, `no_channel` | known at once; nothing went out |
| `not_reached` | `old_version`, `not_delivered` | the session's event tail does not know the line yet, or did not deliver it in time |
| `expired` | null | as for a command |
| `refused` | `unreadable` | a name or value outside the above |
| `unknown` | null | the collector stopped between the start mark and the sending, the board moved, or the run's file cannot be read. It is never started again |

No result yet: nobody can tell whether the session runs, the document does not hold a session yet that just started, or a file it needs cannot be read. That is looked at again every
minute until the request lapses.

## Requirements

Claude Code 2.1.312 or later for the deliverer: the module's tests pass on that build's own engine,
and the carriers were measured live with two background sessions (which run the background
service's build, 2.1.317): `$.session.send` answered `isDelivered: true` for a running session and
`isDelivered: false` with the engine's reason for an unknown name (`No agent named '<name>' is
reachable.`), a name two sessions carry (`2 agents are named '<name>'. Re-send with the ref of the
one you mean: …`) and a stopped session (the unknown-name reason, or right after the stop `Failed to
send to <name>: HTTP 409 — that Remote Control session may have ended or disconnected. …`); a plugin's `$.prompt.submit({
asUser: true })` came back as a `session.append` user row (door `prompt`, origin `plugin`) with the
exact text. Background sessions never held a message, whatever their permission modes, so the held
notice's wording (`hooks/board/fixtures/delivery-notice.txt`) is taken from the build's own strings,
not from a live hold. Below the floor the pane still draws, a toast and a log line say `board:
delivery needs Claude Code ≥ 2.1.312, this is <version>`, and nothing is delivered.

For the live column `python3`, Linux (`/proc`) and `claude agents`; for the work trees `git` and
`gh` signed in. The pane is part of the plugin's hooks module (`we/hooks/board/`, the delivery logic
in `deliver.ts`, the plan reader it shares with `/flow` in `we/hooks/plans/`); `answer.py` appends
the answers, `deliveries.py` the ledger rows, `scripts/board.py answer` a chat answer.
