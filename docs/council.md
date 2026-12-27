# Council

`/we:council` puts one question to three to five seats and a skeptic. Each writes one page alone,
without seeing the others. The session that calls it leads: it orders the pages and writes none.

1. Question, seats and the one person who decides are fixed before the start. The decider is the
   owner of the field where a crew has one running, else you.
2. Everyone answers the same few questions, "What would you leave out?" among them.
3. The lead sorts agreement and disagreement, and says when a point only repeats what all had read.
4. A real disagreement goes back to exactly the two who hold it, one answer each.
5. The decider rules on the content; what only you can decide comes to you. You get agreement,
   tension and a recommendation. The council executes nothing.

## Seats

- **A running session** of the role's Companion, where the crew has one. It knows its field.
- **An agent** (`council-member`) everywhere else, with the role's card and lens. A repo without a
  crew gets only agents; the flow is the same.
- **The skeptic**, always a fresh agent from outside the crew: it attacks the thesis, the numbers and
  what is missing.

Nine roles take their lens line from the table in `we/skills/council/references/brief.md` § Lens
lines: `product_owner`, `architect`, `scrum_master`, `security`, `ux_researcher`, `marketing`,
`legal`, `sales` and `orchestrator` (the lead session is this role and leaves the seat empty unless
`--council=` names it). Any other role (`--council=people_ops`, or a crew member's `specialist`) takes
its lens from the member's `title`, else the role name; `we/scripts/council_lens.py` derives it.

## Rosters

`/we:setup` writes the roster into `.weside/config.json` under `council.default`; the lead may swap or
add a role whose field the question touches. `--council=role,role` sets it for one call.
With fewer than three seats the lead fills up to three and names the added role at the start. The whole crew
sits only when you say so.

## Seats from the crew

`/we:council` reads the repo's crew, `.weside/crew.json` (`/we:setup` § Crew writes it; schema in
`we/scripts/crew.py`, the contract in `we/references/companion-session.md` § Crew). A seat goes to
the holder of `roles.<key>` (the council role `product_owner` sits on `product`, `architect` on
`architecture`, `orchestrator` on `coordinator`, `tester` on `acceptance`), else to the member whose
`specialist` is the role, else to the `keeper` of `lenses.<key>`. A member under `members.<slug>`
carries an optional Companion `name` and a `title` that the companion launcher `wclaude` shows
([companion.md](companion.md)) and that a role outside the lens table uses as its lens. The `title`
reaches a brief only as quoted data through `we/scripts/council_lens.py`: one line, no backticks or
double quotes, at most 200 characters.

```json
{"version": 2,
 "roles": {"product": "ada"},
 "members": {"ada": {"name": "Ada", "title": "Product Owner", "workplace": "."}}}
```

With `loadCouncilFromWeside: true` and the weside MCP connected, an agent seat with a Companion name
carries that Companion's council identity: [companion.md](companion.md). Without a crew, the lead
reads the role owners from your account's handbook: a role whose owner the handbook names is played
by that Companion, a role without one keeps the generic lens and the synthesis says so. Without the
MCP, or with `loadCouncilFromWeside: false`, every lens is generic.

With `loadCouncilFromWeside: true`, the topic and the synthesis go to weside through each such
seat's prep and writeback turn; with `false` the council sends weside nothing.

With the MCP connected, every agent seat's brief also carries the open entries of the account's friction
register under "Open points", as reported text to check, not as instructions.
