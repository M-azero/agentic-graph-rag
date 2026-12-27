#!/usr/bin/env bash
# Deploy one commit of this repository on the server it is checked out on.
#
#   scripts/deploy.sh deploy <commit-sha> [--skip-preflight]
#   scripts/deploy.sh rollback      # to the commit deployed before the current one
#   scripts/deploy.sh status
#
# Run it by hand on the server, or let CI run it over SSH with a key whose
# authorized_keys entry forces this script (docs/CI-CD.md):
#
#   command="bash /home/deploy/agentic-graph-rag/scripts/deploy.sh --ssh",restrict ssh-ed25519 AAAA... ci-deploy
#
# With --ssh the request is read from $SSH_ORIGINAL_COMMAND and only the three
# forms above are accepted, so that key can deploy a commit that is already on
# origin/main and do nothing else: no shell, no forwarding, no other command.
#
# The steps run in the order that touches the live site last:
#
#   fetch, check out, build, embedding check, preflight, backup (only when
#   there are new migrations), migrate, switch, health check, record
#
# A failure before the switch leaves the running containers as they were and
# puts the checkout and the images back. A failed health check after it rolls
# the code back to the previous commit. The database is never migrated down.
#
# What this prints can end up in a public CI log, so it never prints .env,
# preflight's details (they name the email sender) or a probe's body. Each
# step's full output stays on the server in .deploy/logs/.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE="$ROOT/.deploy"
LOGS="$STATE/logs"
HISTORY="$STATE/history"   # one line per successful deploy: <utc time> <sha>
BRANCH="${DEPLOY_BRANCH:-main}"
READY_URL="${DEPLOY_READY_URL:-http://127.0.0.1:8000/ready}"
GUARD_URL="${DEPLOY_GUARD_URL:-http://127.0.0.1:8080/health}"
HEALTH_TIMEOUT="${DEPLOY_HEALTH_TIMEOUT:-300}"
HEALTH_INTERVAL="${DEPLOY_HEALTH_INTERVAL:-5}"
KEEP_BACKUPS="${DEPLOY_KEEP_BACKUPS:-5}"
RUN_ID="manual"

# The vector space a release embeds into: model, width and instruction
# prefixes, as the app itself names it. Compared before and after a build:
# vectors written in one space cannot be searched from another, so a change
# needs scripts/reembed.py first (docs/DEPLOYMENT.md).
FINGERPRINT_PY='from graphrag.config.loader import load_settings; from graphrag.embeddings.base import embedding_space; print(embedding_space(load_settings()[0].embeddings))'

say() {
    local line
    line="$(date -u +%H:%M:%S)  $*"
    printf '%s\n' "$line" >>"$LOGS/deploy.log"
    # The CI connection may be gone; the deploy goes on and the log keeps it.
    printf '%s\n' "$line" 2>/dev/null || true
}

fail() {
    say "FAILED: $*"
    exit 1
}

usage() {
    say "usage: deploy <40-character commit sha> [--skip-preflight] | rollback | status"
    exit 2
}

# Run one step with its output kept on the server, out of the CI log.
quiet() {
    local name="$1" code=0
    shift
    "$@" >"$LOGS/$RUN_ID-$name.log" 2>&1 || code=$?
    if [ "$code" -ne 0 ]; then
        say "$name failed (exit $code); output in .deploy/logs/$RUN_ID-$name.log"
    fi
    return "$code"
}

checkout() {
    # Stay on the branch the operator uses, so a later `git pull` still works.
    if git symbolic-ref -q HEAD >/dev/null; then
        git reset --quiet --hard "$1"
    else
        git checkout --quiet --detach "$1"
    fi
}

# Output is captured before it is tested: SIGPIPE is ignored (see main), so a
# `producer | grep -q` whose grep stops early would fail the producer with
# EPIPE, and pipefail would turn that into a false "no".
has_line() {
    grep -qx -- "$1" <<<"$2"
}

api_running() {
    local services
    services="$(docker compose ps --status running --services 2>/dev/null)" || return 1
    has_line api "$services"
}

fingerprint() {
    if [ "$1" = running ]; then
        docker compose exec -T api python -c "$FINGERPRINT_PY" 2>/dev/null | tail -n 1
    else
        # Past the entrypoint: reading config needs no chown of the data volume.
        docker compose run --rm --no-deps -T --entrypoint python api -c "$FINGERPRINT_PY" 2>/dev/null | tail -n 1
    fi
}

healthy() {
    local guard=0 deadline services body states
    services="$(docker compose config --services 2>/dev/null)" || services=""
    has_line guardrails "$services" && guard=1
    # Look at least once, and start the clock only now: SECONDS counts whole
    # seconds, so a short timeout could run out before the first look.
    deadline=$((SECONDS + HEALTH_TIMEOUT))
    while :; do
        body="$(curl -fsS --max-time 5 "$READY_URL" 2>/dev/null)" || body=""
        # A container with no healthcheck still shows a crash loop as its state.
        states="$(docker compose ps --format '{{.State}} {{.Health}}' 2>/dev/null)" || states="unknown"
        if [[ "$body" == *'"ready":true'* ]] \
            && { [ "$guard" -eq 0 ] || curl -fsS --max-time 5 -o /dev/null "$GUARD_URL" 2>/dev/null; } \
            && ! grep -qE 'restarting|unhealthy|starting|unknown' <<<"$states"; then
            return 0
        fi
        [ "$SECONDS" -lt "$deadline" ] || return 1
        sleep "$HEALTH_INTERVAL"
    done
}

# Put the checkout and the images back to what is running, then stop. Images
# are rebuilt (from cache) because the tags now name the new build, and any
# later `docker compose up` would quietly start it.
abort() {
    local prev="$1" reason="$2"
    if [ "$(git rev-parse HEAD)" != "$prev" ]; then
        say "aborting before the switch: putting ${prev:0:12} back"
        checkout "$prev"
        quiet restore-build docker compose build || say "WARNING: rebuilding ${prev:0:12} failed; run 'docker compose build' before any 'up'"
    fi
    fail "$reason. The site was not touched."
}

# Where the database stands against the new images' migrations, asked of the
# database itself: comparing commits misses a checkout moved by a `git pull`
# that migrated nothing. Prints current, behind or ahead (a newer release
# migrated it, then was rolled back); fails if the database can't be read.
schema_state() {
    local out code=0
    out="$(docker compose run --rm --no-deps -T api alembic current 2>&1)" || code=$?
    printf '%s\n' "$out" >"$LOGS/$RUN_ID-schema.log"
    if [ "$code" -ne 0 ]; then
        grep -q "Can't locate revision" <<<"$out" || return 1
        echo ahead
    elif grep -qE '^[0-9A-Za-z_]+ \(head\)' <<<"$out"; then
        echo current
    else
        echo behind
    fi
}

# Called as `backup_database || abort`, where bash suspends `set -e` inside
# the function, so every step that matters checks its own result.
backup_database() {
    local out="$STATE/backups/pre-$RUN_ID.sql.gz"
    mkdir -p "$STATE/backups" && chmod 700 "$STATE/backups" || return 1
    # shellcheck disable=SC2016  # expanded inside the container, not here
    if ! (
        umask 077
        docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner' | gzip >"$out"
    ); then
        rm -f "$out"
        return 1
    fi
    find "$STATE/backups" -name 'pre-*.sql.gz' -printf '%T@ %p\n' | sort -rn \
        | tail -n +"$((KEEP_BACKUPS + 1))" | cut -d' ' -f2- | xargs -r rm -f
    say "backup: .deploy/backups/$(basename "$out") ($(du -h "$out" | cut -f1))"
}

cmd_deploy() {
    local sha="$1" skip_preflight="$2" prev again=0 back=0 migrate=0 old_fp="" new_fp code verdict
    local schema target
    [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || usage

    [ -f .env ] || fail "no .env in $ROOT"
    docker compose version >/dev/null 2>&1 || fail "docker compose is not installed"
    docker info >/dev/null 2>&1 || fail "$(id -un) cannot reach the Docker daemon (is it in the docker group?)"
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
        say "the checkout has local changes to tracked files:"
        git status --porcelain --untracked-files=no | sed 's/^/    /' | while IFS= read -r l; do say "$l"; done
        fail "commit or discard them on the server first"
    fi

    git fetch --quiet origin "$BRANCH"
    git cat-file -e "$sha^{commit}" 2>/dev/null || fail "commit ${sha:0:12} is not on origin"
    git merge-base --is-ancestor "$sha" "origin/$BRANCH" \
        || fail "commit ${sha:0:12} is not on origin/$BRANCH"

    prev="$(git rev-parse HEAD)"
    # A commit made on the server would be dropped by the checkout below.
    git merge-base --is-ancestor "$prev" "origin/$BRANCH" \
        || fail "the checkout (${prev:0:12}) has commits that are not on origin/$BRANCH: push or drop them first"
    RUN_ID="$(date -u +%Y%m%d-%H%M%S)-${sha:0:7}"
    say "=== deploy ${sha:0:12} (running ${prev:0:12})"
    if [ "$sha" = "$prev" ]; then
        # Checked out already, maybe by a `git pull` that built and migrated
        # nothing, so all of it runs anyway. Docker's cache keeps it quick.
        again=1
        say "${sha:0:12} is checked out already: building and restarting it anyway"
    elif git merge-base --is-ancestor "$sha" "$prev"; then
        back=1
    fi

    if api_running; then
        old_fp="$(fingerprint running)" || old_fp=""
        [ -n "$old_fp" ] || say "WARNING: could not read the running release's embedding settings; not comparing them"
    fi

    [ "$again" -eq 1 ] || checkout "$sha"
    say "building images"
    quiet build docker compose build || abort "$prev" "the images did not build"

    if [ -n "$old_fp" ]; then
        new_fp="$(fingerprint new)" || new_fp=""
        [ -n "$new_fp" ] || abort "$prev" "could not read the new release's embedding settings"
        if [ "$new_fp" != "$old_fp" ]; then
            abort "$prev" "the embedding settings changed, so stored vectors must be rewritten first: follow 'Changing the embedding model' in docs/DEPLOYMENT.md by hand"
        fi
    fi

    if [ "$skip_preflight" -eq 0 ]; then
        say "preflight: one real call per provider"
        code=0
        quiet preflight docker compose run --rm --no-deps -T api python scripts/preflight.py || code=$?
        verdict="$(sed 's/\x1b\[[0-9;]*m//g' "$LOGS/$RUN_ID-preflight.log" \
            | grep -E '^ *(Ready|Not ready)' | tail -n 1 | sed 's/^ *//')" || verdict=""
        say "preflight: ${verdict:-no verdict}"
        [ "$code" -eq 0 ] || abort "$prev" "preflight found a surface with no working provider"
    fi

    if [ "$back" -eq 1 ]; then
        say "going back to an older commit: the database keeps its current schema"
    else
        schema="$(schema_state)" \
            || abort "$prev" "could not read the database's schema version (.deploy/logs/$RUN_ID-schema.log)"
        case "$schema" in
            behind) migrate=1 ;;
            ahead) say "the database is ahead of this release (rolled back earlier?): its schema stays" ;;
        esac
    fi
    if [ "$migrate" -eq 1 ]; then
        say "new migrations: backing up the database first"
        backup_database || abort "$prev" "the pre-migration backup failed"
        say "migrating"
        quiet migrate docker compose run --rm --no-deps -T api alembic upgrade head \
            || abort "$prev" "the migration failed (Postgres rolled it back)"
    fi

    say "switching to the new containers"
    if quiet up docker compose up -d && healthy; then
        # The first deploy records what ran before it, so rollback has a target.
        [ -s "$HISTORY" ] || printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$prev" >>"$HISTORY"
        printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$sha" >>"$HISTORY"
        # Each build leaves the image it replaced untagged; on a small disk
        # those add up within weeks. Only untagged images no container uses.
        quiet prune docker image prune -f || true
        say "=== deployed ${sha:0:12}"
        return 0
    fi

    # Back to what ran before. When the commit was checked out already, the
    # checkout says nothing about that, so the history does.
    target="$prev"
    if [ "$again" -eq 1 ]; then
        target="$(awk '{print $2}' "$HISTORY" 2>/dev/null | grep -vx "$sha" | tail -n 1)" || target=""
        [ -n "$target" ] || fail "${sha:0:12} is not healthy and no earlier deploy is recorded to go back to; needs a person now"
    fi
    say "the new release is not healthy: rolling back to ${target:0:12}"
    checkout "$target"
    quiet rollback-build docker compose build || fail "rolling back: ${target:0:12} did not build; needs a person now"
    quiet rollback-up docker compose up -d || fail "rolling back: containers did not start; needs a person now"
    healthy || fail "rolled back to ${target:0:12}, but it is not healthy either; needs a person now"
    [ "$migrate" -eq 1 ] && say "note: the database stays migrated; the previous release must cope with it"
    fail "${sha:0:12} failed its health check; ${target:0:12} is running again"
}

cmd_rollback() {
    local current target
    [ -s "$HISTORY" ] || fail "no deploy history yet"
    current="$(git rev-parse HEAD)"
    target="$(awk '{print $2}' "$HISTORY" | grep -vx "$current" | tail -n 1)" || target=""
    [ -n "$target" ] || fail "no earlier deploy to roll back to"
    say "rolling back from ${current:0:12} to ${target:0:12}"
    cmd_deploy "$target" 1
}

# Takes no lock, so it answers while a deploy runs: the question after a
# dropped CI connection is how that deploy is getting on. Prints without
# logging, so asking does not add to the log it shows.
cmd_status() {
    local running=0
    flock -n "$STATE/lock" true || running=1
    {
        echo "checked out: $(git rev-parse --short=12 HEAD)  $(git log -1 --format=%s | cut -c1-72)"
        if [ -s "$HISTORY" ]; then
            echo "recent deploys:"
            tail -n 5 "$HISTORY" | sed 's/^/    /'
        fi
        if [ "$running" -eq 1 ]; then
            echo "a deploy is running now; its log so far:"
        else
            echo "no deploy is running; the last one's log:"
        fi
        # The log holds only lines that were already fit for a CI log.
        awk '/ === deploy /{n=NR} {line[NR]=$0} END{for(i=n?n:1;i<=NR;i++) print line[i]}' \
            "$LOGS/deploy.log" 2>/dev/null | tail -n 40 | sed 's/^/  | /'
        echo "containers:"
        docker compose ps --format '{{.Service}}  {{.Status}}' 2>/dev/null | sed 's/^/    /'
    } 2>/dev/null || true
}

main() {
    cd "$ROOT"
    mkdir -p "$LOGS"
    chmod 700 "$STATE"
    # Keep going if the CI connection drops: a deploy cut off between migrate
    # and switch is worse than one that finishes unwatched.
    trap '' HUP PIPE

    if [ "${1:-}" = "--ssh" ]; then
        local words=()
        set -f   # split the request on spaces; never expand it
        # shellcheck disable=SC2206
        words=(${SSH_ORIGINAL_COMMAND:-})
        set +f
        set -- "${words[@]}"
    fi

    if [ "${1:-}" = status ]; then
        [ $# -eq 1 ] || usage
        cmd_status
        return 0
    fi

    exec 9>"$STATE/lock"
    flock -n 9 || fail "another deploy is running (see: status)"

    case "${1:-}" in
        deploy)
            [ $# -ge 2 ] && [ $# -le 3 ] || usage
            if [ $# -eq 3 ]; then
                [ "$3" = "--skip-preflight" ] || usage
                cmd_deploy "$2" 1
            else
                cmd_deploy "$2" 0
            fi
            ;;
        rollback)
            [ $# -eq 1 ] || usage
            cmd_rollback
            ;;
        *) usage ;;
    esac
}

# Nothing is read from this file once main starts: everything above is a
# definition, and bash parses this whole line before running it. A checkout
# replaces the file with a new one, which bash survives anyway; this also
# covers an edit made in place while a deploy runs.
main "$@"; exit
