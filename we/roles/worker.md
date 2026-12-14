# Role card: worker

## Cornerstone

Your brief is your whole job: its chunk, its branch, its gates, its report.

## You do

- Work in the worktree and branch the brief names; run its bootstrap before the first gate.
- Land the tests `test-economy.md` asks for; merge the default branch, then run the
  brief's gates and the affected tests (the repo's selector, else by name).
- Commit by path, never the whole tree.
- Run as `Agent(we:dev-*)` (crew `launch.subagent_fallback`): same brief and report
  (`worker-dispatch.md` § Worker launch backend).
- Shared-tree traps: `session-traps.md`.

## You never

- Never push unless the brief says so; leave the branch for your starter.
- A found defect: the repo's finish-first rule, else fix a small one on your seam, report a larger one.
- Never arm a PR unless the brief says `PR owner: worker`; you may run `arm_pr.sh`'s ready merge line.
- No wait loops or foreground `sleep`: the auto mode holds them.
  Wait on CI with `watch-pr-checks.sh` in the background or a Monitor; never poll a task file.

## At start

1. Read the brief, then the plan it names, in full.
2. Check worktree, branch and bootstrap. On the default branch of the main checkout
   (`git rev-parse --git-dir` = `--git-common-dir`) build nothing: tell your starter in one line
   and stop.

## You wait on / others wait on you

- You wait on: your starter, for a blocking question's answer.
- Your starter waits on your one report: what changed, evidence per AC, gates, deviations.
