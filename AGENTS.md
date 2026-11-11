# LanGear Agent Guide

LanGear is an AI-assisted English retelling training app.

## Worktree Documentation Policy

- In feature worktrees, keep changes code-scoped unless the user explicitly asks for documentation edits
- Do not update project `README.md`, `PRD.md`, or `PRD_BASELINE.md` as part of routine worktree implementation, because those edits create avoidable merge conflicts
- Defer documentation rewrites until the related functionality is complete and merged, then update docs once in a final pass
- When documentation is intentionally deferred under this rule, say so explicitly in the final response

## Commit Message Policy

- Future commit messages should use concise Chinese descriptions by default
- The title should include the main change points
- Only commit task-related files unless explicitly asked otherwise


## Quickfire Backend Routing

- When the user mentions backend debugging, server logs, upload tracing, ASR results, grading results, batch data, OSS audio, NocoDB records, validation failures, or other production/backend investigation topics, use the `quickfire-server-debug` skill first
- Skill path: `/Users/damien/.codex/skills/quickfire-server-debug/SKILL.md`

## Repo Layout

```text
frontend/
  src/
  tests/
  e2e/

backend/
  app/
  migrations/
  tests/
  scripts/

docs/
scripts/
skills/
```

## Run Commands

- Frontend dev: `cd frontend && pnpm dev` (default port `3002`)
- Frontend E2E: `cd frontend && pnpm test:e2e`
- Backend dev: edit in the local task worktree; use staging Compose at `/home/kemove/langear/dev/compose/docker-compose.yml` for remote execution when needed. Verify the selected source mount and dev/release mode before syncing; hot reload applies only in dev mode.
- Backend tests: on staging, use `/home/kemove/langear/dev/compose/test-backend.sh` with pytest arguments to isolate the test database and external credentials.

## Server Access

- Production: `ssh langear-prod`; repo `/srv/langear/prod/repo`, Compose `/srv/langear/prod/compose/docker-compose.yml`, env `/srv/langear/prod/env/backend.env`.
- Staging backend runtime: `ssh zhaohui-staging-server` over the existing FRP SSH gateway (`8.159.139.145:20224`); repo `/home/kemove/langear/dev/repo`, Compose `/home/kemove/langear/dev/compose/docker-compose.yml`. Application development defaults to local worktrees.
- New dev starts from the deployed prod commit and uses an independent PostgreSQL copy. Do not use the live production database for development.
- Public dev preview: `https://8.159.139.145:7145` (IP:port, no domain required); it serves the staging frontend and API through FRP. The IP certificate is self-signed. Local `pnpm dev` proxies `/api` directly to this FRP origin; no extra SSH tunnel is needed. `18004` is an optional private staging tunnel; `18000` is the historical production tunnel and requires explicit `LANGEAR_ALLOW_PROD_PROXY=1` to select.
- `/srv/langear/dev/repo` and `dev.langear.cn` are legacy routes, not the active backend development entry. Do not assume the domain serves the static assets deployed on prod: its DNS still points to `lanproject-dev`.
- Use the `langear-backend-prod` skill (display name: LanGear Backend Debugger) for environment routing, investigation, and remote backend work. See `docs/operations/dev-prod-workflow.md` for the current workflow.

## Release Rules

- CI tests and packages frontend/backend from one Git SHA; it does not deploy frontend separately.
- Use `python3 scripts/release/manage.py stage --run <RUN_ID>` for immutable staging acceptance, `approve --checks <evidence>` to record completed checks, and `promote --sha <SHA>` for a production plan. Production execution requires authorization and `--execute`.
- Use `manage.py dev` to resume staging hot reload after acceptance. Fixed releases use `compose/release.override.yml`; never bypass it with a base-only backend restart.
- Runtime release records and image IDs are authoritative; deployments do not automatically switch the source checkout.

## Environment Rules

- Frontend env lives in `frontend/.env`
- Backend env lives in `backend/.env`
- Do not rely on repo root `.env` for backend runtime
- Do not hardcode API keys

## Integration Rules

- ASR must use `qwen3-asr-flash`
- Gemini must use the official `google-genai` SDK path only
- Gemini relay endpoints are allowed when explicitly configured through GOOGLE_GEMINI_BASE_URL; continue using the official google-genai SDK and record the endpoint/provider used for model evaluations
- Do not add Gemini runtime fallback branches
- Backend Gemini config should come from `backend/.env`
- OSS user audio and reference audio are handled by backend adapters

## Working Rules

- Do not use `agent-browser` in this project, including its CLI, skill, or wrappers. Use the existing Playwright tests or direct API checks for verification instead.
- Prefer minimal, task-scoped changes
- Do not mix unrelated dirty files into a commit
- Add or update tests when behavior changes
- Prefer reading existing code before changing architecture
- `CLAUDE.md` is a symlink to `AGENTS.md`; treat `AGENTS.md` as the single source of truth

## Agent skills

### Issue tracker

LanGear issues are tracked in Linear via the `managing-langear` workflow, not GitHub Issues. See `docs/agents/issue-tracker.md`.

### Triage labels

Use the default triage label vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Use a single-context layout rooted at the repository root. See `docs/agents/domain.md`.

### Product language

- Treat `CONTEXT.md` as the canonical glossary for learner-facing agent terminology
- Use `Study Session` for retelling practice and card-level feedback
- Use `Dialogue Session` for post-lesson scenario dialogue practice; do not treat it as a `Study Session`
- In the first version, the default `Dialogue Entry Point` is the explicit button shown after all cards in a lesson are completed

### Tech stack skills

When working in this repo, prefer these local Codex skills under `~/.codex/skills`:

- `~/.codex/skills/vue/SKILL.md`
- `~/.codex/skills/nuxt/SKILL.md`
- `~/.codex/skills/pinia/SKILL.md`
- `~/.codex/skills/vite/SKILL.md`
- `~/.codex/skills/vitepress/SKILL.md`
- `~/.codex/skills/vitest/SKILL.md`
- `~/.codex/skills/unocss/SKILL.md`
- `~/.codex/skills/pnpm/SKILL.md`

## Key Files

- `AGENTS.md`
- `README.md`
