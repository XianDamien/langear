---
name: langear-debugger
description: Debug LanGear backend, database routing, containers, ASR/AI workers, and local/staging/production environment confusion. Use for HTTP 500s, auth failures, "which database is actually running", stale worktrees or legacy runtimes, worker health, logs, and post-cleanup verification.
---

# LanGear Debugger

Use this skill when the question is **what is actually running**, not how to deploy a new
release. For release/database migration workflows use `langear-deploy`.

## Environment map

| Environment | Access | Runtime | Active database |
|---|---|---|---|
| Local | this Mac | backend `127.0.0.1:8004`, Vite `3002` | `langear_local` on Homebrew PostgreSQL `127.0.0.1:5432` |
| Staging | `ssh zhaohui-staging-server` | `langear-staging-dev-backend` on `127.0.0.1:8004`; preview `https://8.159.139.145:7145` | `langear_staging` on `langear-lan3132-test-postgres` |
| Production | `ssh langear-prod` | `langear-prod-backend` (`app.main:app`, legacy) | `langear` on `langear-prod-postgres`, revision `a8f2d4c6e9b1` |

Staging detail:

- `langear-staging-dev-postgres` holds `langear_legacy_snapshot`, a copy of the legacy
  production schema. It is **not** the active core database.
- The release override reads `env/backend.env` plus `env/review.env`. The effective
  `CORE_DATABASE_URL` lives in `review.env`; `DATABASE_URL` alone is not used by
  `core.main`.
- The preview Nginx routes `/api/` to the active backend only. Ports 8005/8006/8008 were
  old isolated worktree runtimes and must not be used for current verification.
- `langear-dialogue-agent` is still required by `CORE_DIALOGUE_AGENT_URL`. Do not stop it.
  Dialogue data for the active product lives in `langear_staging`; there is no separate
  active dialogue database.

Retired on 2026-10-22 (do not recreate):

- databases `langear_core`, `lan3132_preview`, `dialogue_agent_preview`
- containers `langear-lan30-backend`, `langear-lan3132-backend`,
  `langear-dialogue-backend`
- worktrees `lan-30`, `lan-31-32-review`, `lan-21-dialogue-agent` had no unique
  mergeable work; their remaining dirty files were older versions of code already in
  `dev/staging`.

## Inspect before changing anything

```bash
ssh zhaohui-staging-server 'docker ps --format "{{.Names}}|{{.Status}}" | grep langear'
ssh zhaohui-staging-server 'cat /home/kemove/langear/dev/releases/current.json'
ssh zhaohui-staging-server 'docker exec langear-staging-dev-backend sh -c "python -c \"from core.config import get_settings; import urllib.parse as u; p=u.urlparse(get_settings().database_url); print(p.hostname, p.path)\""'
ssh zhaohui-staging-server 'docker exec langear-lan3132-test-postgres sh -c "psql -U \$POSTGRES_USER -d langear_staging -Atc \"select version_num from alembic_version\""'
curl -kfsS https://8.159.139.145:7145/health
```

Never print values of `CORE_DATABASE_URL`, `CORE_CONFIRMATION_SECRET`, provider keys, or
`env/*.env` contents. Print only host names, database names, revisions, and key names.

## Local backend startup

The local backend serves `/api/v1` and must use PostgreSQL; SQLite is rejected by
`core/config.py`.

```bash
cd backend
secret=$(awk -F= '/^CORE_CONFIRMATION_SECRET=/{sub(/^CORE_CONFIRMATION_SECRET=/,""); print}' .env.development.local | tr -d '"' | head -1)
CORE_DATABASE_URL='postgresql+psycopg://damien@127.0.0.1:5432/langear_local' \
CORE_CONFIRMATION_SECRET="$secret" \
CORE_COOKIE_SECURE=false \
CORE_UPLOAD_PREFIX='dev/staging/recordings' \
.venv/bin/uvicorn core.main:app --host 127.0.0.1 --port 8004 --reload --env-file .env
```

`--env-file .env` supplies provider/OSS keys. `CORE_CONFIRMATION_SECRET` is required
(minimum 32 characters); `CORE_COOKIE_SECURE=false` is required for HTTP localhost.

Start the worker separately with the same environment:

```bash
.venv/bin/python -c "import runpy; from dotenv import load_dotenv; load_dotenv('.env'); runpy.run_module('core.processing', run_name='__main__')"
```

## Worker health

The worker healthcheck reads `/tmp/langear-review-worker.heartbeat` and requires the
heartbeat to be less than 600 seconds old. The heartbeat is updated only at the top of
the loop, so a single hanging provider call (for example Gemini) makes the worker
unhealthy while the API remains healthy.

Diagnose:

```bash
ssh zhaohui-staging-server 'docker inspect langear-staging-dev-review-worker-1 --format "{{.State.Health.Status}} {{json .State.Health}}"'
ssh zhaohui-staging-server 'docker exec langear-staging-dev-review-worker-1 sh -c "cat /tmp/langear-review-worker.heartbeat"'
ssh zhaohui-staging-server 'docker logs --tail=40 -t langear-staging-dev-review-worker-1'
```

If the heartbeat is stale:

1. Restart the worker through the release override:
   `docker compose -f compose/docker-compose.yml -f compose/release.override.yml restart review-worker`
2. If it immediately hangs on the same job, inspect `processing_outbox` and the
   `attempts` row. The worker holds the row lock and its transaction open during the
   provider call, so the retry counter is not committed yet.
3. Mark only the stuck job/attempt as failed (or move `next_attempt_at` forward) so the
   worker can continue. Do not delete the database or truncate the outbox.

## Common failures

| Symptom | Cause | Action |
|---|---|---|
| `/api/v1/auth/me` returns 500 locally | Vite proxy targets a port with no backend, usually `127.0.0.1:8004` when the local backend is stopped | Start the local backend; verify with `curl http://127.0.0.1:8004/health` |
| Login returns 500 / cookie not persisted | wrong `CORE_DATABASE_URL` or `CORE_COOKIE_SECURE=true` over HTTP | Use `langear_local` and `CORE_COOKIE_SECURE=false` |
| `database_url` validation error | URL is SQLite or missing `CORE_` prefix | Use `postgresql+psycopg://...` and export `CORE_DATABASE_URL` |
| Staging backend healthy, worker unhealthy | hanging provider call, stale heartbeat | Follow the worker section; restart, then isolate the stuck job |
| Changes not visible on staging | runtime is a fixed release image | Use `langear-deploy`; source sync alone does not change the image |

## Safety

- Staging is release mode unless `releases/current.json` says otherwise. Restart through
  the release override; do not start a base-only backend with a different image.
- Read-only investigation needs no extra approval. Database drops, container removal,
  and data edits require explicit scope.
- Production is still the legacy `langear` schema and backend. Do not infer production
  behavior from local or staging core tables.
