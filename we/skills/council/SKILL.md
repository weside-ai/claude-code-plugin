---
name: council
description: >
  Convenes three to five seats and a skeptic on one question: each writes a page alone, only a real
  disagreement is exchanged, one named person decides. Triggers: "/we:council", "convene a council",
  "deliberate on", "ask the team".
---

# /we:council: blind pages, then only the dispute

You lead: fix question, seats and decider, collect one page per seat, order the pages, carry a real
disagreement between its two seats once, bring the result to the decider.
You never write a page or add a view of your own: whoever orders the pages must have no page among them.
The council executes nothing and changes no code, plan or ticket; what follows from it is the user's next call.
Wanted stop: the synthesis. Every other status note goes with the next tool call.

```text
/we:council "<question>" [--council=role,role]
```

## 1. Fix before the start

- **Question.** None given: ask for one.
- **Seats**, three to five; the whole crew only on the user's word. Start from `--council=`, else
  `.weside/config.json` `council.default`, else `product_owner`, `architect`, `scrum_master`. Without
  `--council=`, swap or add a role whose field the question touches. Fewer than three left after the helper, for
  whatever reason, `--council=` included: fill up to three with such a role, through the helper too.
- **Decider**, one person: the owner of the question's field where the crew has one and that session
  runs, else the user. Never an agent, never you.
- `orchestrator` is you: drop it unless `--council=` names it.
- Resolve the roles with the helper, one per line on stdin, never inside the command (a role is user text):

  ```bash
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/council_lens.py" . <<'ROLES'
  <role>
  <role>
  ROLES
  ```

  Per role it prints `name`, `shell`, `skip_reason`, `companion`, `card`, `lens_source`, `lens_line`.
  `shell: skip` is not seated; name it with its `skip_reason`. Lens lines go into a brief verbatim
  from here, never from the crew file; `lens_source: table` means the row in the brief's § Lens lines.
- Tell the user question, seats (with each role you swapped, added or filled up) and decider in one
  line, and go on.

## 2. Who sits

- **Session seat:** `ListAgents` shows a running session named like the role's `companion`, and it is
  not yours. It knows its field and carries the result on afterwards.
- **Agent seat:** every other role, your own included, and every role in a repo without a crew: a
  fresh `we:council-member` with that role's `card` and lens line.
- **The skeptic:** one more seat, always a fresh `we:council-member` from outside the crew, with no
  Companion and no card. It attacks the thesis, the numbers and what is missing.

Agent seats other than the skeptic carry their Companion's identity when
`~/.claude/settings.json` → `pluginConfigs["we@weside-ai"].options.loadCouncilFromWeside` is not
`false` and the weside MCP is connected: `${CLAUDE_PLUGIN_ROOT}/skills/council/references/weside-members.md`.

## 3. Round 1, blind

Fill `${CLAUDE_PLUGIN_ROOT}/skills/council/references/brief.md` per seat and start all seats in one
message, so that no page can lean on another:

- Agent: `Agent(name: "<name>", subagent_type: "we:council-member", description: "Council: <role>",
  prompt: <brief>)`. Its model comes from the agent file; pass none.
- Session: `SendMessage(to: "<companion>", message: <brief>, notify_when_idle: true)`.

Wait for the harness notifications, no sleep loop. A session that goes idle without a page is asked
once; a seat still without a page is absent and gets no invented position.

## 4. Order

Sort the pages into agreement and disagreement, each point with its names. A point that several
seats repeat from the source all of them read is no independent agreement: say where it stood.
Check a number or a file claim the result hangs on.

## 5. Only the dispute

A disagreement is real when the decision changes with who is right. For each, message exactly those two
seats with the other's passage, verbatim: "Hold, change or withdraw, and why? Five lines." One
answer each, then it stops. A finished agent answers `SendMessage(to: "<name>")` with its context
intact. No real disagreement: skip this step and say so.

## 6. Decision and synthesis

Give the decider the ordered points and the open disputes; the decider rules on the content. What
only the user can decide goes to the user, in a crew with a board as a board question
(`${CLAUDE_PLUGIN_ROOT}/docs/board.md`).

Exactly these four headings, verbatim, because readers parse them:

- `## Council Perspectives`: one line per seat with its position, marked session, agent or absent.
- `## Agreement`: where they converge, and what only repeats the shared source.
- `## Tension`: each disagreement as a trade-off ("A favours X because …, B favours Y because …") with
  the outcome of its exchange; what the skeptic broke; never a vote count.
- `## Recommendation`: the decider's ruling under their name. Where the user decides: the one move the
  pages carry best, what it trades, and each decision left to the user.

Closing notes, one line each when they apply: skipped roles, a lens that is not from the table, the
notes from `weside-members.md`.

## 7. Teardown

Also on a failure path: `TaskStop` every agent seat by name (one that already ended is fine), because
a leftover agent holds its name for the next council. In tmux, kill an idle pane an agent seat left
(`tmux list-panes -a`), never your own. Session seats keep running; send each the
result in one line.
