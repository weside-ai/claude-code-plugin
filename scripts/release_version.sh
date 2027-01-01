#!/usr/bin/env bash
# Raise the plugin version once after a merge, with a PR that changes only that line. Run by the
# session that rolls the plugin out, before `claude plugins update` (AGENTS.md § Versioning).
#
# Usage: release_version.sh [--dry-run]     --dry-run prints the number and stops
#
# The number comes from the commits on origin/main since the last one that changed the version:
# `type!:` or a `BREAKING CHANGE:` footer raises the major, `feat` the minor, all else the patch.
# Nothing changed under we/ since then: nothing to do.
# Run it again right before the merge: what landed while the PR waited may ask for a higher number,
# and the next range starts only after that merge. The second run confirms the number or exits 3.
# It never pushes to main and arms nothing; the PR goes through the checks like any other.
# Exits: 0 done or nothing to do, 1 the number is not above main's or git/gh failed, 2 usage or a
# worker, 3 a version PR with another number is still open.

set -euo pipefail

PLUGIN_JSON="we/.claude-plugin/plugin.json"
BRANCH_PREFIX="chore/plugin-version-"
DRY=""
case "${1:-}" in
    "") ;;
    --dry-run) DRY=1 ;;
    *) echo "usage: release_version.sh [--dry-run]" >&2; exit 2 ;;
esac
if [[ -z "$DRY" && "${WE_ROLE:-}" == worker ]]; then
    echo "a worker releases no version: the session that rolls out does" >&2
    exit 2
fi
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$here/vercmp.sh"
cd "$here/.."

version_at() { git show "$1:$PLUGIN_JSON" | jq -er .version; }

git fetch --quiet origin main
main=$(git rev-parse origin/main)
current=$(version_at "$main")
# the commit on main's own line that brought the current number (a merge counts as one change)
since=""
while read -r sha; do
    if [[ "$(version_at "$sha^" 2>/dev/null || true)" != "$current" ]]; then since=$sha; break; fi
done < <(git rev-list --first-parent "$main" -- "$PLUGIN_JSON")
[[ -n "$since" ]] || { echo "no commit that set $current found (shallow clone?)" >&2; exit 1; }

if git diff --quiet "$since" "$main" -- we; then
    echo "nothing to release: we/ is unchanged since $current"
    exit 0
fi
subjects=$(git log --format=%s "$since..$main")
bodies=$(git log --format=%b "$since..$main")
IFS=. read -r major minor patch <<<"$current"
if grep -qE '^[a-z]+(\([^)]*\))?!: ' <<<"$subjects" || grep -qE '^BREAKING[ -]CHANGE: ' <<<"$bodies"; then
    next="$((major + 1)).0.0"
elif grep -qE '^feat(\([^)]*\))?: ' <<<"$subjects"; then
    next="$major.$((minor + 1)).0"
else
    next="$major.$minor.$((patch + 1))"
fi
if [[ -n "$DRY" ]]; then echo "$current -> $next"; exit 0; fi

branch="$BRANCH_PREFIX$next"
# only this repo's own branches: a fork can name its branch the same
open=$(gh pr list --state open --base main --limit 100 --json headRefName,url,isCrossRepository \
    --jq ".[] | select(.isCrossRepository == false) | select(.headRefName | startswith(\"$BRANCH_PREFIX\")) | \"\(.headRefName) \(.url)\"")
if [[ -n "$open" ]]; then
    if [[ "$open" == "$branch "* && "$open" != *$'\n'* ]]; then
        echo "$next is still the number, merge it once it is green: ${open#* }"
        exit 0
    fi
    echo "the number is $next now, but another version PR is open; close it and run this again:" >&2
    echo "$open" >&2
    exit 3
fi

tree=$(mktemp -d)
trap 'git worktree remove --force "$tree" >/dev/null 2>&1 || true; rm -rf "$tree"' EXIT
git worktree add --quiet --detach "$tree" "$main"
# the one line, not jq's own layout of the file
sed -i.bak -E "s/^(  \"version\": \")[^\"]*(\".*)$/\1$next\2/" "$tree/$PLUGIN_JSON"
rm -f "$tree/$PLUGIN_JSON.bak"
[[ "$(jq -r .version "$tree/$PLUGIN_JSON")" == "$next" ]] || { echo "could not set the version line" >&2; exit 1; }
git -C "$tree" commit --quiet -m "chore: version $next" -- "$PLUGIN_JSON"

# another session may have released meanwhile
git fetch --quiet origin main
now=$(version_at origin/main)
if [[ "$(vercmp "$next" "$now")" != 1 ]]; then
    echo "$next is not above main's $now: run it again" >&2
    exit 1
fi
# no open PR has this branch (read above): one left by a failed or closed PR is replaced
left=$(git ls-remote origin "refs/heads/$branch" | cut -f1)
git -C "$tree" push --quiet --force-with-lease="refs/heads/$branch:$left" origin "HEAD:refs/heads/$branch"
url=$(gh pr create --base main --head "$branch" --title "chore: version $next" --body "Raises the plugin version $current -> $next for what was merged since; nothing else.

Compat repo checked: no, only the version number

## Verification

**Oracle:** the Version Bump Check, which lets a new number pass only when nothing else changed.")
echo "$current -> $next: $url"
echo "once it is green run this script again, then merge it and run the plugin update"
