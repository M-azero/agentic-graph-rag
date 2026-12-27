# CI/CD

Every pull request and every push to `main` runs the checks below. A push to
`main` that passes all of them is offered to production. You approve it in
GitHub, and the server deploys that exact commit with `scripts/deploy.sh`.

```
pull request / push ──► quality · web · proxy · images · shell
                        integration · migrations · hygiene
                                       │
                                     ci-ok ───────► (push to main only)
                                                    deploy ── approve ──► ssh ──► scripts/deploy.sh
```

The server builds its own images, as it always has. Nothing is pushed to a
registry: the proxy image has the deployment's name baked in, and publishing
it from this public repository would tie the two together.

## The checks

| Job | What it catches |
|---|---|
| `quality` | ruff over `src tests migrations scripts`, mypy (advisory), the unit suite |
| `web` | a chat UI or admin console that no longer type-checks or builds |
| `proxy` | a Caddyfile that Caddy rejects, a proxy image that won't build |
| `images` | an API or guard image that won't build. Smoke tests: the API image imports and parses the production profile, the guard starts and answers `/health` |
| `shell` | ShellCheck on the scripts, and `tests/deploy/run.sh`, which walks `deploy.sh` through deploys, aborts, rollbacks and refusals with docker stood in for |
| `integration` | the Postgres and Redis tests |
| `migrations` | upgrade, model and migration drift (`alembic check`), and the downgrade path |
| `hygiene` | keys and tokens anywhere in the history (gitleaks, output redacted), and private names in the tree or this change's commit messages |
| `ci-ok` | green when every job above is. This is the one check to require in branch protection |

The eval harness ([EVALUATION.md](EVALUATION.md)) is not part of CI. It
spends real provider tokens, so run it by hand with `make eval`.

## What a deploy does

`scripts/deploy.sh deploy <sha>`, on the server, in the order that touches the
live site last:

1. **Refuses** a commit that is not on `origin/main`, a checkout with local
   edits to tracked files or commits made on the server, or a second deploy
   while one runs.
2. **Checks out and builds** the new images. The running containers are
   untouched. A commit that is checked out already (by a `git pull`, say)
   goes through every step all the same: a pull builds and migrates nothing.
3. **Compares the embedding space** (model, width, prefixes) with the running
   release's. If it changed, it stops: stored vectors must be rewritten first
   ([Changing the embedding model](DEPLOYMENT.md#changing-the-embedding-model)).
4. **Runs preflight** inside the new image: one real call per provider. It
   stops if a surface has no working provider. Only the verdict is printed.
5. **Backs up and migrates**, only when the database is behind the new
   images, as `alembic current` reports it: a `pg_dump` into
   `.deploy/backups/` (the last five are kept), then `alembic upgrade head`.
   The old containers are still serving at this point, so every migration must
   work with the release before it (see below). Going back to an older commit
   never migrates, and a database ahead of the code (after a rollback) is left
   as it is.
6. **Switches**: `docker compose up -d` recreates what changed. Expect a short
   outage while the API starts, as with `make up`.
7. **Waits for health**: `/ready` reports `ready`, the guard answers, and no
   container is `starting`, `unhealthy` or restarting in a loop. The wait is
   five minutes at most. If it fails, it **rolls the code back** to the
   previous commit, or, when the commit was checked out already, to the last
   one in `.deploy/history`.
8. **Records** the commit in `.deploy/history`. The first deploy also records
   the commit that ran before it, so `rollback` has somewhere to go. Then it
   prunes the untagged images the build replaced, which would otherwise fill
   the disk within weeks.

A failure in steps 1–5 leaves the site exactly as it was. The script puts back
the previous checkout and rebuilds its images, so a later `docker compose up`
can't start a half-deployed build. The database is never migrated down.

Each step's full output stays on the server in `.deploy/logs/`. That folder,
the backups and the history are all under `.deploy/`, which git ignores.

## One-time setup

Replace `<server-ip>` with the server's address. The paths assume the repo is
at `/home/deploy/agentic-graph-rag`, owned by the `deploy` user.

### 1. Prepare the server

`deploy.sh` must already be on the server for CI to call it. After this change
is on `main`, copy it in once by hand, without moving the checkout:

```bash
cd ~/agentic-graph-rag
git status --short --untracked-files=no   # must print nothing; deploys refuse local edits
git fetch origin main
git show origin/main:scripts/deploy.sh > scripts/deploy.sh
docker info >/dev/null && echo "docker: ok"   # the deploy user needs the docker group
bash scripts/deploy.sh status
```

Don't `git pull` instead. The first deploy then sees where the server really
is, so it migrates from there and has the running commit to roll back to. The
copied script is untracked until that deploy checks out the commit that tracks
it.

`deploy.sh` uses plain `docker compose`, so the server's `.env` must name
everything the site runs: `COMPOSE_FILE` (base plus integrations) and, if you
use any, `COMPOSE_PROFILES`.

### 2. Make a deploy key

On your PC. The key is for CI only: no passphrase, and used nowhere else.

```bash
ssh-keygen -t ed25519 -N "" -C ci-deploy -f ci-deploy
```

### 3. Authorize it for one command

Append one line to `/home/deploy/.ssh/authorized_keys`. Use `>>` and keep the
key you log in with. Editing this file does not touch the sshd configuration.

```
command="bash /home/deploy/agentic-graph-rag/scripts/deploy.sh --ssh",restrict ssh-ed25519 AAAA...contents of ci-deploy.pub... ci-deploy
```

`command=` makes every login with this key run `deploy.sh --ssh`, whatever
the client asked for. `restrict` turns off port, agent and X11 forwarding and
the pty. `deploy.sh --ssh` then accepts only `deploy <40-char sha>
[--skip-preflight]`, `rollback` and `status`. A leaked key can deploy a
commit that is already on `main`, and nothing else.

Check both halves from your PC:

```bash
ssh -i ci-deploy deploy@<server-ip> status   # prints the status
ssh -i ci-deploy deploy@<server-ip> id       # refused with a usage line
```

### 4. Pin the host key

CI never trusts a host key on first use. Scan the key, then confirm it is the
server's own before you store it:

```bash
ssh-keyscan -t ed25519 <server-ip> > known_hosts.txt     # add -p PORT if not 22
ssh-keygen -lf known_hosts.txt                           # fingerprint as scanned
ssh deploy@<server-ip> ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub   # as the server has it
```

The two fingerprints must match. `known_hosts.txt` is the
`DEPLOY_KNOWN_HOSTS` secret.

### 5. Create the `production` environment

GitHub → Settings → Environments → New environment → `production`:

- **Required reviewers**: yourself. Every deploy then waits for your
  approval. Without a reviewer, every green push to `main` deploys on its own.
- **Deployment branches and tags**: Selected branches → `main`.
- **Environment secrets**:

  | Secret | Value |
  |---|---|
  | `DEPLOY_SSH_KEY` | the whole private key file `ci-deploy` |
  | `DEPLOY_KNOWN_HOSTS` | the whole of `known_hosts.txt` |
  | `DEPLOY_HOST` | the server's IP address |
  | `DEPLOY_PORT` | only if SSH is not on 22 |
  | `PUBLIC_HEALTH_URL` | optional: `https://<your-domain>/api/health`, checked after each deploy |

- **Environment variable** `DEPLOY_USER`: only if the user is not `deploy`.

Use the IP rather than the domain for `DEPLOY_HOST`. GitHub masks a secret's
exact value in logs, and ssh's errors print the address as you gave it. The
user is a variable rather than a secret because masking a common word like
`deploy` would blank it out of every log line.

Then delete `ci-deploy` and `known_hosts.txt` from your PC, or move them into
your password manager.

### 6. Repository settings

- **Variable** `DEPLOY_ENABLED` = `true` (Settings → Secrets and variables →
  Actions → Variables). This turns the deploy job on. Without it, CI tests
  but never deploys.
- **Secret** `PRIVATE_PATTERNS`: the names that must never appear in this
  repository, one extended regex per line, case ignored. For example, your
  domain, the server's IP, a personal handle:

  ```
  example\.com
  203\.0\.113\.7
  my-handle
  ```

  The check prints where a match is, never what matched. It skips when the
  secret is empty, and on pull requests from forks, which get no secrets. Try
  a list locally before saving it:

  ```bash
  PRIVATE_PATTERNS="$(cat patterns.txt)" bash scripts/check-private-names.sh
  ```

- **Code security**: turn on secret scanning with push protection, Dependabot
  alerts and Dependabot security updates. They are free on public
  repositories. Security updates cover the Python dependencies, which
  `.github/dependabot.yml` leaves out on purpose; its weekly updates also
  skip major versions of the web apps' packages, which need code changes.
  The file explains both.
- **Branch protection**, if you merge through pull requests: a ruleset on
  `main` that requires the `ci-ok` status check.

## Deploying by hand

Actions → **Deploy** → Run workflow:

- `deploy`: `main`, another branch's head, or a commit sha. The commit must be
  on `main`. Tick *skip preflight* to save its provider calls.
- `rollback`: redeploys the release before the current one (from
  `.deploy/history`), without preflight.
- `status`: what is checked out, the last deploys, the last deploy's log and
  the containers. It answers while a deploy runs.

Each run waits for approval like a CI deploy. On the server itself:

```bash
bash scripts/deploy.sh deploy "$(git rev-parse origin/main)"   # after a git fetch
bash scripts/deploy.sh rollback
bash scripts/deploy.sh status
```

If the CI connection drops mid-deploy, the deploy carries on: the script
ignores the hangup, and its log is on the server. Run `status` to see how it
ended.

## Rolling back

- **Automatic**: a release that fails its health check is replaced by the
  previous one within the same run.
- **By hand**: `rollback` swaps between the last two releases, so running it
  twice gets you back where you started. To go further back, `deploy` that
  commit's sha.
- **The database is never migrated down.** A rolled-back release runs against
  the newer schema, so migrations must be *expand, then contract*:
  1. Add columns and tables that the old code ignores, and deploy.
  2. Ship the code that uses them.
  3. Drop what is no longer read, in a later deploy.

  A migration that renames or drops something the previous release reads
  breaks the rollback, and the old code between steps 5 and 6.

To undo a migration by hand, the pre-migration dump is in `.deploy/backups/`.
It is a plain `pg_dump --no-owner`, so restore it into an empty database:

```bash
docker compose stop api                      # and worker, if you run it
docker compose exec -T postgres sh -c 'dropdb -U "$POSTGRES_USER" "$POSTGRES_DB" && createdb -U "$POSTGRES_USER" "$POSTGRES_DB"'
gunzip -c .deploy/backups/pre-<run>.sql.gz | docker compose exec -T postgres sh -c 'psql -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Then deploy the release that matches that schema.

## Public logs

This repository is public, so its Actions logs are too. The pipeline is built
so that nothing private reaches them:

- The host, key and known-hosts entry are secrets. GitHub masks their values.
- `deploy.sh` prints step names and verdicts. Never `.env`, never preflight's
  details (they name the email sender), never a probe's response body.
- The public health check runs `curl` silently, so a failure can't print the
  URL.
- No environment URL is set: the repository's deployments page would show it.

Keep it that way when changing the workflows: no `set -x`, no `env` dumps, no
printing a config file, and no new secret with a short, common value.

## Changing the pipeline

- A change to `deploy.sh` takes effect from the deploy **after** the one that
  ships it. Each deploy runs the copy already on the server.
- Before pushing a change to the script or the workflows:

  ```bash
  bash tests/deploy/run.sh        # Linux, WSL, or: docker run --rm -v "$PWD:/repo" ubuntu:24.04 ...
  shellcheck -x scripts/*.sh tests/deploy/run.sh
  docker run --rm -v "$PWD:/repo" -w /repo rhysd/actionlint:latest
  ```
