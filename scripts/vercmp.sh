# shellcheck shell=bash
# Sourced by check-version-bump.sh and release_version.sh.
# vercmp A B: prints -1, 0 or 1 (numeric per dot-separated part, missing parts count 0)
vercmp() {
    local IFS=.
    # shellcheck disable=SC2206
    local -a a=($1) b=($2)
    local i x y
    for i in 0 1 2; do
        x=${a[$i]:-0}; y=${b[$i]:-0}
        if ((10#$x > 10#$y)); then echo 1; return; fi
        if ((10#$x < 10#$y)); then echo -1; return; fi
    done
    echo 0
}
