#!/usr/bin/env bash
# shellcheck disable=SC2016  # GraphQL and jq variables stay literal
# Says loudly that Claude Review never read a head because its quota was exhausted: such a check is
# green, so the PR merges unread. A hint, no gate: it always exits 0. Called by `arm_pr.sh` before a
# `ready` line and by `watch-pr-checks.sh` before a merged or green final line.
#
# Usage: review_unread.sh <owner/repo> <PR> <head sha>
#
# Prints nothing, or one line:
#   WARNING: Claude Review did not read <sha8> (quota); rerun it after the reset: gh run rerun <run-id> -R <repo>
# The source is the PR's `<!-- claude-review-status -->` comment with `no verdict (quota)`. It names
# no head but links its workflow run, so it counts only when that run belongs to <head sha> and no
# `<!-- claude-code-review -->` verdict is newer. One GraphQL call reads both; of the comments the
# newest 100. A failed read says one short line on stderr.
# That comment is written by a project's own `.github/workflows/claude-code-review.yml` (weside-core and
# its sibling repos) when it lets an exhausted quota pass as green; they own the format. A workflow that
# fails the check on a quota, like this repo's, writes none: the red check already says it.
set -uo pipefail

REPO=${1:-} PR=${2:-} SHA=${3:-}
READ='query($owner:String!,$name:String!,$number:Int!,$sha:GitObjectID!){repository(owner:$owner,name:$name){
  object(oid:$sha){... on Commit{checkSuites(first:100){nodes{workflowRun{databaseId}}}}}
  pullRequest(number:$number){comments(last:100){nodes{body updatedAt}}}}}'
# The run id of the head's unread review, or nothing.
JQ='.data.repository as $r
  | [$r.object.checkSuites.nodes[]?.workflowRun.databaseId // empty | tostring] as $runs
  | [$r.pullRequest.comments.nodes[]?] as $all
  | ([$all[] | select(.body | startswith("<!-- claude-review-status -->"))] | max_by(.updatedAt)) as $status
  | select($status != null and ($status.body | contains("no verdict (quota)")))
  | select(any($all[]; (.body | startswith("<!-- claude-code-review -->") and (test("^[^\\n]*\\s*<!-- VERDICT:ERROR -->") | not))
      and .updatedAt >= $status.updatedAt) | not)
  | $status.body | [scan("/actions/runs/([0-9]+)")[0]] | last // empty
  | select(. as $run | $runs | index($run) != null)'
if ! run=$(gh api graphql -f query="$READ" -f owner="${REPO%%/*}" -f name="${REPO#*/}" -F number="$PR" -f sha="$SHA" \
  --jq "$JQ" 2>/dev/null); then
  echo "Claude Review comment not readable on ${SHA:0:8}" >&2
elif [ -n "$run" ]; then
  echo "WARNING: Claude Review did not read ${SHA:0:8} (quota); rerun it after the reset: gh run rerun $run -R $REPO"
fi
exit 0
