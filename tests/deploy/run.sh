#!/usr/bin/env bash
# Tests for scripts/deploy.sh, with stand-ins for docker and curl.
#
#   bash tests/deploy/run.sh
#
# Builds a throwaway "origin" repository and a "server" checkout of it, then
# deploys, aborts, rolls back and refuses, checking what the script ran, which
# commit it left checked out and what it recorded. Needs bash, git, flock and
# GNU findutils: CI's Ubuntu runner, the server, or `docker run ubuntu`.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="$HERE/../../scripts/deploy.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

export FAKE="$WORK/fake" SERVER="$WORK/server"
export DEPLOY_HEALTH_TIMEOUT=1 DEPLOY_HEALTH_INTERVAL=1
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.test
export GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.test
mkdir -p "$FAKE" "$WORK/bin"
export PATH="$WORK/bin:$PATH"

# -- stand-ins -----------------------------------------------------------------

cat >"$WORK/bin/docker" <<'EOF'
#!/usr/bin/env bash
echo "docker $*" >>"$FAKE/calls"
[ "$1" = info ] && exit 0
[ "$*" = "image prune -f" ] && exit 0
[ "$1" = compose ] || exit 1
shift
case "$*" in
    "version") ;;
    "ps --status running --services") printf 'api\npostgres\n' ;;
    "config --services") [ -f "$FAKE/slow_config" ] && sleep 1.5
        printf 'api\npostgres\nguardrails\n' ;;
    "ps --format {{.State}} {{.Health}}") printf 'running healthy\nrunning \n' ;;
    "ps --format {{.Service}}  {{.Status}}") echo "api  Up 2 minutes (healthy)" ;;
    "exec -T api python -c "*) echo "a log line"; cat "$FAKE/fp_running" ;;
    "run --rm --no-deps -T --entrypoint python api -c "*) cat "$FAKE/fp_new" ;;
    "run --rm --no-deps -T api python scripts/preflight.py")
        printf 'PASS  email  Sender <noreply@private.example>\n\n  %s\n' "$(cat "$FAKE/preflight_verdict")"
        exit "$(cat "$FAKE/preflight_code")" ;;
    # The database's schema version is a count of migrations applied; the
    # images' head is the count in the checkout they were built from.
    "run --rm --no-deps -T api alembic current")
        head=$(( $(find "$SERVER/migrations/versions" -name '*.py' | wc -l) ))
        rev=$(( $(cat "$FAKE/db_rev") ))
        echo "INFO  [alembic.runtime.migration] Context impl PostgresqlImpl." >&2
        [ -f "$FAKE/db_down" ] && { echo "connection refused" >&2; exit 1; }
        if [ "$rev" -gt "$head" ]; then
            echo "FAILED: Can't locate revision identified by '000$rev'" >&2
            exit 1
        fi
        if [ "$rev" -eq "$head" ]; then echo "000$rev (head)"; elif [ "$rev" -gt 0 ]; then echo "000$rev"; fi ;;
    "run --rm --no-deps -T api alembic upgrade head")
        code="$(cat "$FAKE/migrate_code")"
        [ "$code" -eq 0 ] && find "$SERVER/migrations/versions" -name '*.py' | wc -l >"$FAKE/db_rev"
        exit "$code" ;;
    "exec -T postgres sh -c "*) echo "-- a dump" ;;
    "build") exit "$(cat "$FAKE/build_code")" ;;
    "up -d") ;;
    *) echo "unexpected: docker compose $*" >&2; exit 99 ;;
esac
EOF

cat >"$WORK/bin/curl" <<'EOF'
#!/usr/bin/env bash
echo "curl $*" >>"$FAKE/calls"
url="${*: -1}"
case "$url" in
    */ready)
        if [ -f "$FAKE/bad_sha" ] && [ "$(git -C "$SERVER" rev-parse HEAD)" = "$(cat "$FAKE/bad_sha")" ]; then
            exit 22
        fi
        echo '{"ready":true,"neo4j":true,"redis":true,"database":true}' ;;
    */health) ;;
    *) exit 7 ;;
esac
EOF
chmod +x "$WORK/bin/docker" "$WORK/bin/curl"

reset_fakes() {
    : >"$FAKE/calls"
    echo 'model-1||' >"$FAKE/fp_running"
    echo 'model-1||' >"$FAKE/fp_new"
    echo "Ready." >"$FAKE/preflight_verdict"
    echo 0 >"$FAKE/preflight_code"
    echo 0 >"$FAKE/migrate_code"
    echo 0 >"$FAKE/build_code"
    rm -f "$FAKE/bad_sha" "$FAKE/db_down" "$FAKE/slow_config"
}
echo 1 >"$FAKE/db_rev"   # the server runs A, migrated: a database outlives every scenario

# -- the repositories ----------------------------------------------------------

git init -q --bare -b main "$WORK/origin.git"
git clone -q "$WORK/origin.git" "$WORK/seed" 2>/dev/null
cd "$WORK/seed"
git checkout -q -B main   # older git names an empty clone's branch by its own default
mkdir -p scripts migrations/versions
cp "$SCRIPT" scripts/deploy.sh
printf '.env\n.deploy/\n' >.gitignore
echo "one" >migrations/versions/0001.py
git add -A && git commit -qm "A: first release"
A="$(git rev-parse HEAD)"
echo "two" >migrations/versions/0002.py
git add -A && git commit -qm "B: a migration"
B="$(git rev-parse HEAD)"
echo "c" >app.txt
git add -A && git commit -qm "C: code only"
C="$(git rev-parse HEAD)"
echo "d" >app.txt
git add -A && git commit -qm "D: code only"
D="$(git rev-parse HEAD)"
# E rewrites deploy.sh itself, moving every line, as a release that changes
# the script does: the old copy is the one running while E is checked out.
{ head -n 1 scripts/deploy.sh; seq 1 200 | sed 's/^/# padding /'; tail -n +2 scripts/deploy.sh; } >deploy.new
mv deploy.new scripts/deploy.sh
git add -A && git commit -qm "E: deploy.sh changes"
E="$(git rev-parse HEAD)"
echo "three" >migrations/versions/0003.py
git add -A && git commit -qm "F: a migration"
F="$(git rev-parse HEAD)"
echo "g" >app.txt
git add -A && git commit -qm "G: code only"
G="$(git rev-parse HEAD)"
git push -q origin main
git checkout -qb side
echo "side" >app.txt
git commit -qam "not on main"
SIDE="$(git rev-parse HEAD)"
git push -q origin side

git clone -q "$WORK/origin.git" "$SERVER" 2>/dev/null
git -C "$SERVER" reset -q --hard "$A"
echo "SECRET_VALUE=do-not-print" >"$SERVER/.env"

# -- assertions ----------------------------------------------------------------

PASSED=0
OUT="$WORK/out"

run() {  # run <expected exit> <args...>: deploy.sh with output in $OUT
    local want="$1" got=0
    shift
    bash "$SERVER/scripts/deploy.sh" "$@" >"$OUT" 2>&1 || got=$?
    if [ "$got" != "$want" ]; then
        echo "FAIL: deploy.sh $* exited $got, expected $want"
        sed 's/^/    | /' "$OUT"
        exit 1
    fi
}

check() {  # check <description> <command...>
    local what="$1"
    shift
    if ! "$@"; then
        echo "FAIL: $what"
        echo "    output:"; sed 's/^/    | /' "$OUT"
        echo "    calls:"; sed 's/^/    | /' "$FAKE/calls"
        exit 1
    fi
    PASSED=$((PASSED + 1))
}

head_is() { [ "$(git -C "$SERVER" rev-parse HEAD)" = "$1" ]; }
called() { grep -qF -- "$1" "$FAKE/calls"; }
not_called() { ! grep -qF -- "$1" "$FAKE/calls"; }
calls_of() { grep -cF -- "$1" "$FAKE/calls" || true; }
said() { grep -qF -- "$1" "$OUT"; }
last_deployed() { [ "$(tail -n 1 "$SERVER/.deploy/history" | cut -d' ' -f2)" = "$1" ]; }
private_kept_out() { ! grep -qE 'private\.example|do-not-print' "$OUT"; }
has_backup() { compgen -G "$SERVER/.deploy/backups/pre-*.sql.gz" >/dev/null; }

# -- scenarios -------------------------------------------------------------------

echo "forward, with a new migration"
reset_fakes
run 0 deploy "$B"
check "checked out B" head_is "$B"
check "recorded B" last_deployed "$B"
check "and A before it, as rollback's target" [ "$(head -n 1 "$SERVER/.deploy/history" | cut -d' ' -f2)" = "$A" ]
check "pruned the replaced images" called "docker image prune -f"
check "built" called "docker compose build"
check "backed up before migrating" called "exec -T postgres sh -c"
check "migrated" called "alembic upgrade head"
check "switched" called "docker compose up -d"
check "backup file kept" has_backup
check "preflight verdict shown" said "preflight: Ready."
check "nothing private printed" private_kept_out

echo "forward, code only"
reset_fakes
run 0 deploy "$C"
check "checked out C" head_is "$C"
check "no migration" not_called "alembic upgrade head"
check "no backup" not_called "exec -T postgres"

echo "the embedding settings changed"
reset_fakes
echo 'model-2|1024|' >"$FAKE/fp_new"
run 1 deploy "$D"
check "C is checked out again" head_is "$C"
check "images rebuilt for C" [ "$(calls_of "docker compose build")" = 2 ]
check "site not touched" not_called "docker compose up -d"
check "says why" said "embedding settings changed"
check "nothing recorded" last_deployed "$C"

echo "preflight finds a dead surface"
reset_fakes
echo "Not ready: at least one required dependency is down." >"$FAKE/preflight_verdict"
echo 1 >"$FAKE/preflight_code"
run 1 deploy "$D"
check "C is checked out again" head_is "$C"
check "site not touched" not_called "docker compose up -d"
check "verdict shown, details not" said "preflight: Not ready"
check "nothing private printed" private_kept_out

echo "the build fails"
reset_fakes
echo 1 >"$FAKE/build_code"
run 1 deploy "$D"
check "C is checked out again" head_is "$C"
check "site not touched" not_called "docker compose up -d"

echo "the new release is unhealthy"
reset_fakes
echo "$D" >"$FAKE/bad_sha"
run 1 deploy "$D"
check "rolled back to C" head_is "$C"
check "switched twice" [ "$(calls_of "docker compose up -d")" = 2 ]
check "says so" said "failed its health check"
check "nothing recorded" last_deployed "$C"

echo "rollback"
reset_fakes
run 0 rollback
check "back on B" head_is "$B"
check "no preflight on a rollback" not_called "scripts/preflight.py"
check "never migrates down" not_called "alembic"
check "says the schema stays" said "keeps its current schema"

echo "over SSH"
reset_fakes
SSH_ORIGINAL_COMMAND="deploy $D; rm -rf /" run 2 --ssh
check "extra words refused" head_is "$B"
SSH_ORIGINAL_COMMAND="sh -c id" run 2 --ssh
check "other commands refused" head_is "$B"
SSH_ORIGINAL_COMMAND="deploy $D --skip-preflight" run 0 --ssh
check "deployed D" head_is "$D"
check "preflight skipped" not_called "scripts/preflight.py"

echo "refusals"
reset_fakes
run 1 deploy "$SIDE"
check "a commit off main is refused" said "is not on origin/main"
run 2 deploy "${D:0:12}"
check "a short sha is refused" head_is "$D"
echo "local edit" >>"$SERVER/app.txt"
run 1 deploy "$C"
check "a dirty checkout is refused" said "local changes to tracked files"
git -C "$SERVER" checkout -q -- app.txt
echo "server-only" >"$SERVER/local.txt"
git -C "$SERVER" add local.txt
git -C "$SERVER" commit -qm "made on the server"
run 1 deploy "$C"
check "a commit made on the server is refused" said "commits that are not on origin/main"
git -C "$SERVER" reset -q --hard "$D"
: >"$FAKE/calls"
run 0 deploy "$D"
check "a commit checked out already is built all the same" called "docker compose build"
check "and restarted" called "docker compose up -d"
check "and says so" said "checked out already"
lines_before="$(wc -l <"$SERVER/.deploy/logs/deploy.log")"
run 0 status
check "status reports the commit" said "checked out: ${D:0:12}"
check "status shows the last deploy's log" said "=== deploy ${D:0:12}"
check "asking adds nothing to the log" [ "$(wc -l <"$SERVER/.deploy/logs/deploy.log")" = "$lines_before" ]

echo "while another deploy runs"
reset_fakes
exec 8>"$SERVER/.deploy/lock"
flock -n 8
run 1 deploy "$C"
check "a second deploy is refused" said "another deploy is running"
check "and touches nothing" head_is "$D"
run 0 status
check "status still answers" said "a deploy is running now"
flock -u 8
exec 8>&-

echo "a release that rewrites deploy.sh"
reset_fakes
run 0 deploy "$E"
check "checked out E" head_is "$E"
check "recorded E" last_deployed "$E"
check "finished cleanly" said "=== deployed ${E:0:12}"

echo "pulled by hand, never built or migrated"
reset_fakes
git -C "$SERVER" fetch -q origin
git -C "$SERVER" reset -q --hard "$F"   # all `git pull` does
run 0 deploy "$F"
check "built" called "docker compose build"
check "the database was behind: backed up" called "exec -T postgres sh -c"
check "and migrated" called "alembic upgrade head"
check "recorded F" last_deployed "$F"

echo "checked out already, and unhealthy"
reset_fakes
git -C "$SERVER" reset -q --hard "$G"
echo "$G" >"$FAKE/bad_sha"
run 1 deploy "$G"
check "back on the last commit deployed" head_is "$F"
check "says so" said "${F:0:12} is running again"
check "nothing recorded" last_deployed "$F"

echo "the database is ahead of the code"
reset_fakes
run 0 rollback   # F to E: the schema keeps F's migration
check "back on E" head_is "$E"
run 0 deploy "$E"
check "not migrated" not_called "alembic upgrade head"
check "says why" said "ahead of this release"
check "recorded E" last_deployed "$E"

echo "the database can't be read"
reset_fakes
touch "$FAKE/db_down"
run 1 deploy "$F"
check "E is checked out again" head_is "$E"
check "site not touched" not_called "docker compose up -d"
check "says why" said "could not read the database's schema version"

echo "a docker slower than the health timeout"
reset_fakes
touch "$FAKE/slow_config"   # outlasts DEPLOY_HEALTH_TIMEOUT=1
run 0 deploy "$E"
check "the containers were looked at" called "compose ps --format {{.State}} {{.Health}}"
check "recorded E" last_deployed "$E"

echo "ok: $PASSED checks passed"
