#!/usr/bin/env bash
# Fail when a tracked file, or a commit message in a range, matches one of the
# patterns in $PRIVATE_PATTERNS: one extended regex per line, case ignored.
#
#   PRIVATE_PATTERNS="$(cat ~/private-patterns.txt)" scripts/check-private-names.sh [<commit range>]
#
# CI passes the patterns from a repository secret, so the list of names kept
# out of this public repository (a domain, a server, a person) stays out of it
# too. Only where a match is gets printed (file:line, or a commit), never what
# matched: a public repository's CI logs are public.
#
# Commit messages are checked, author fields are not: they carry the author's
# address on every commit by design.

set -euo pipefail

if [ -z "${PRIVATE_PATTERNS:-}" ]; then
    echo "PRIVATE_PATTERNS is empty: nothing to check (docs/CI-CD.md)"
    exit 0
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
printf '%s\n' "$PRIVATE_PATTERNS" | tr -d '\r' | { grep -v '^[[:space:]]*$' || true; } >"$work/patterns"
if [ ! -s "$work/patterns" ]; then
    echo "PRIVATE_PATTERNS holds no patterns: nothing to check"
    exit 0
fi

found=0

# git's own errors are dropped: a bad pattern is quoted back in them, and the
# patterns are the secret.
code=0
git grep -I -n -i -E -f "$work/patterns" -- . >"$work/hits" 2>/dev/null || code=$?
case "$code" in
    0)
        echo "::error::Private names in tracked files (where, not what):"
        cut -d: -f1,2 "$work/hits" | sort -u
        found=1
        ;;
    1) echo "tracked files: clean" ;;
    *)
        echo "::error::git grep could not use the patterns (exit $code); check each line is an extended regex"
        exit 2
        ;;
esac

if [ -n "${1:-}" ]; then
    commits="$(git rev-list "$1" 2>/dev/null)" || {
        echo "::error::not a commit range here: $1"
        exit 2
    }
    # One file per message, searched by git grep too: the same regex dialect
    # as above, where some grep builds abort on several patterns with -i.
    mkdir "$work/messages"
    for c in $commits; do
        git log -1 --format=%B "$c" >"$work/messages/$c"
    done
    code=0
    if [ -n "$commits" ]; then
        (cd "$work/messages" && git grep --no-index -l -I -i -E -f "$work/patterns" -- .) \
            >"$work/bad" 2>/dev/null || code=$?
    else
        code=1
    fi
    case "$code" in
        0)
            echo "::error::Private names in commit messages:"
            sed 's|^\./||; s/^/  /' "$work/bad" | sort
            found=1
            ;;
        1) echo "commit messages in $1: clean" ;;
        *)
            echo "::error::git grep could not read the commit messages (exit $code)"
            exit 2
            ;;
    esac
fi

exit "$found"
