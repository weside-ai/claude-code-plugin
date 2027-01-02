#!/usr/bin/env bash
# Raise the plugin version on main after a merge: one commit that changes that one line, pushed
# straight to main. Run by the session that rolls the plugin out, before `claude plugins update`
# (AGENTS.md § Versioning), never by a worker.
#
# Usage: release_version.sh [--dry-run]     --dry-run prints the number and stops
#
# The number comes from the commits on origin/main since the last one that changed the version:
# `type!:` or a `BREAKING CHANGE:` footer raises the major, `feat` the minor, all else the patch.
# Nothing changed under we/ since then: nothing to do.
# The push is never forced. When main moved on meanwhile the script reads and computes again, three
# times at most. Your checkout stays as it is: the commit is made in a worktree of its own.
# Exits: 0 released or nothing to do, 1 nothing was released (the reason on stderr), 2 usage or a
# worker.

set -euo pipefail

PLUGIN_JSON="we/.claude-plugin/plugin.json"
TRIES=3
DRY=""
case "${1:-}" in
    "") ;;
    --dry-run) DRY=1 ;;
    *) echo "usage: release_version.sh [--dry-run]" >&2; exit 2 ;;
esac
if [[ "${WE_ROLE:-}" == worker ]]; then
    echo "a worker releases no version: the session that rolls out does" >&2
    exit 2
fi
cd "$(dirname "${BASH_SOURCE[0]}")/.."

die() { echo "$1; nothing was released" >&2; exit 1; }
version_at() { git show "$1:$PLUGIN_JSON" | jq -er .version; }
rest_at() { git show "$1:$PLUGIN_JSON" | jq -S 'del(.version)'; }
above() {  # above A B: A is the higher number, compared per part
    local -a a b
    local i
    IFS=. read -ra a <<<"$1"
    IFS=. read -ra b <<<"$2"
    for i in 0 1 2; do
        if ((10#${a[$i]:-0} != 10#${b[$i]:-0})); then
            ((10#${a[$i]:-0} > 10#${b[$i]:-0}))
            return
        fi
    done
    return 1
}

compute() {  # sets main, current and next; exits 0 when there is nothing to release
    local sha since="" subjects bodies major minor patch
    git fetch --quiet origin main
    main=$(git rev-parse origin/main)
    current=$(version_at "$main")
    # the commit on main's own line that brought the current number (a merge counts as one change)
    while read -r sha; do
        if [[ "$(version_at "$sha^" 2>/dev/null || true)" != "$current" ]]; then since=$sha; break; fi
    done < <(git rev-list --first-parent "$main" -- "$PLUGIN_JSON")
    [[ -n "$since" ]] || die "no commit that set $current found (shallow clone?)"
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
    above "$next" "$current" || die "$next is not above main's $current"
}

only_the_version_line() {  # only_the_version_line <commit>: one commit on $main, one line of one file
    [[ "$(git rev-parse "$1^")" == "$main" ]] &&
        [[ "$(git diff --numstat "$main" "$1")" == "1"$'\t'"1"$'\t'"$PLUGIN_JSON" ]] &&
        [[ "$(rest_at "$1")" == "$(rest_at "$main")" && "$(version_at "$1")" == "$next" ]]
}

compute
if [[ -n "$DRY" ]]; then echo "$current -> $next"; exit 0; fi

tree=$(mktemp -d)
trap 'git worktree remove --force "$tree" >/dev/null 2>&1 || true; rm -rf "$tree"' EXIT
git worktree add --quiet --detach "$tree" "$main"
for ((try = 1; ; try++)); do
    git -C "$tree" checkout --quiet --detach "$main"
    # the one line, not jq's own layout of the file
    sed -i.bak -E "s/^(  \"version\": \")[^\"]*(\".*)$/\1$next\2/" "$tree/$PLUGIN_JSON"
    rm -f "$tree/$PLUGIN_JSON.bak"
    git -C "$tree" commit --quiet -m "chore: version $next" -- "$PLUGIN_JSON" || die "the commit failed"
    commit=$(git -C "$tree" rev-parse HEAD)
    only_the_version_line "$commit" || die "the commit changes more than the version line"
    if why=$(git -C "$tree" push --quiet origin "$commit:refs/heads/main" 2>&1); then
        echo "$current -> $next on main (${commit:0:12}); now run the plugin update"
        exit 0
    fi
    was=$main
    compute
    [[ "$main" != "$was" ]] || die "the push was refused: $why"
    [[ "$try" -lt "$TRIES" ]] || die "main moved on during each of $TRIES tries: run it again"
done
