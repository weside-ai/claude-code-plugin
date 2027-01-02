#!/usr/bin/env bash
# Check that a PR leaves the plugin version alone: two open PRs with a number of their own collide
# in plugin.json. The number rises on main after the merge (scripts/release_version.sh).
#
# Usage: check-version-bump.sh
# Env: VERSION_MAIN_REF (default origin/main). Compared with the merge base, so a main that moved on
# meanwhile turns no PR red.

set -euo pipefail

PLUGIN_JSON="we/.claude-plugin/plugin.json"

base=$(git merge-base "${VERSION_MAIN_REF:-origin/main}" HEAD)
old=$(git show "$base:$PLUGIN_JSON" | jq -r .version)
new=$(git show "HEAD:$PLUGIN_JSON" | jq -r .version)

if [[ "$new" == "$old" ]]; then
    echo "Version untouched: $old"
    exit 0
fi
echo "ERROR: this PR changes the version in $PLUGIN_JSON ($old -> $new)."
echo "Set it back to $old (merge main first if it moved). The session that rolls the plugin out"
echo "raises the number after the merge: scripts/release_version.sh"
exit 1
