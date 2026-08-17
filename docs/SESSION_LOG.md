# SESSION_LOG.md — AI Incident Commander

Chronological development log. Every meaningful session appends an entry using the
template below. Read the latest entry's "Exact next step" at the start of every new
session — see Session Start Protocol in `CLAUDE.md`.

---

## Session 0

**Date:** 2026-08-17

### Objective
Initialize the project: establish the persistent documentation system (CLAUDE.md +
docs/), propose repository structure, define the MVP and milestone plan, and set up an
isolated local Python environment — without starting application implementation.

### Completed
- Initialized a git repository (previously not one).
- Created `CLAUDE.md` with permanent engineering rules, stack, agent roster, core
  principles, anti-scope-creep guardrails, and Session Start/End + Change Control
  protocols.
- Created `docs/ARCHITECTURE.md` describing the target (pre-implementation)
  architecture: system overview (SPE vs. app vs. app's own observability), end-to-end
  data flow, LangGraph agent graph, agent responsibility table, persistence model, LLM
  provider abstraction, and explicit boundaries/non-goals.
- Created `docs/ROADMAP.md` with an MVP definition and 21 milestones across 4 phases
  (Foundation, MVP agent pipeline, Breadth & interface, Polish & demo readiness), each
  with objective/scope/dependencies/acceptance criteria and status.
- Created `docs/DECISIONS.md` with 9 initial ADRs (Gemini + provider abstraction,
  LangGraph, Postgres-as-truth/Redis-transient, simulated production environment,
  deterministic Action Planner, mandatory structured outputs, human approval /
  simulated execution, pgvector for RAG, Docker-Compose-only infra) plus a tracked list
  of 5 open questions requiring user approval before relevant milestones proceed.
- Created `docs/DEVELOPMENT.md` documenting current (pre-implementation) state and
  Windows venv activation instructions (PowerShell, cmd, Git Bash).
- Created `.gitignore` covering Python, Node, env files, and OS/editor cruft, including
  `.venv/`.
- Created an isolated Python virtual environment at `.venv/` via the standard `venv`
  module (Python 3.11.9). Verified it contains only `pip`/`setuptools` — no global
  installs performed.

### Files changed
- `CLAUDE.md` (new)
- `docs/ARCHITECTURE.md` (new)
- `docs/ROADMAP.md` (new)
- `docs/DECISIONS.md` (new)
- `docs/DEVELOPMENT.md` (new)
- `docs/SESSION_LOG.md` (new, this file)
- `.gitignore` (new)
- `.venv/` (new, gitignored, not committed)

### Tests run
None — no application code exists yet. `.venv` isolation was verified manually
(`pip list` shows only `pip`/`setuptools`; venv `python --version` confirmed 3.11.9).

### Test results
N/A.

### Decisions made
ADR-001 through ADR-009 in `docs/DECISIONS.md` (see file for full detail). Five open
questions logged there are **not yet decided** and block their respective milestones
(CI fidelity, RAG embedding model, auth/multi-user scope, repo visibility, frontend
timing relative to backend).

### Problems discovered
None — repository was empty prior to this session.

### Known issues
None yet; no code exists to have issues.

### Current project state
Documentation-only. Git repository initialized but nothing has been committed yet (no
commit was created this session — commits are only made when explicitly requested).
`.venv/` exists locally and is gitignored. No backend, frontend, Docker Compose stack,
database, or agent code exists. Milestone 0 in `docs/ROADMAP.md` is complete pending
the user's explicit go-ahead to begin Milestone 1.

### Exact next step
Await explicit user instruction to begin **Milestone 1: Local dev environment
skeleton** (`docs/ROADMAP.md`). Do not start it, or any other milestone, unprompted.
When authorized: create `docker-compose.yml` (Postgres + Redis services only, per
Milestone 1 scope — no backend/frontend containers required to pass its acceptance
criteria unless also scoped in), a `backend/` FastAPI skeleton with `pyproject.toml`/
`requirements.txt` installed into the existing `.venv`, a `frontend/` Next.js + TS +
Tailwind + shadcn/ui skeleton, and an `.env.example`. Also resolve or explicitly defer
the 5 open questions in `docs/DECISIONS.md` as they become blocking.

---

## Session 1

**Date:** 2026-08-17

### Objective
Resolve the 5 open decisions blocking further work, then implement Milestone 1 (local
dev environment skeleton) exactly as scoped — no further milestones.

### Completed
- Resolved all 5 open questions in `docs/DECISIONS.md` as ADR-010 through ADR-014:
  CI runs `MockProvider`-only initially (no Compose integration tests in CI yet); RAG
  embeddings use local `sentence-transformers` (no paid/hosted embedding API); MVP is
  single-user with no multi-user auth; repository is public; frontend functionality
  begins after the Phase 1 backend/agent MVP, not earlier.
- Implemented Milestone 1 in full:
  - `backend/`: FastAPI skeleton (`app/main.py`) with `GET /health` → `{"status":"ok"}`,
    `requirements.txt` + `requirements-dev.txt` (adds `pytest`/`httpx`), a passing test
    (`tests/test_health.py`), `Dockerfile`, `.dockerignore`.
  - `frontend/`: Next.js 14 (App Router) + TypeScript + Tailwind CSS skeleton, with
    shadcn/ui conventions in place (`components.json`, `lib/utils.ts`, CSS variables in
    `tailwind.config.ts`/`globals.css`) though no shadcn components installed yet; one
    placeholder page; `Dockerfile`, `.dockerignore`.
  - `docker-compose.yml`: 4 services — `postgres` (`pgvector/pgvector:pg16`, chosen
    over plain `postgres` so Milestone 2's pgvector requirement doesn't force an image
    swap later; extension not enabled/used yet), `redis:7-alpine`, `backend`,
    `frontend` — with a shared named volume for Postgres data and `${VAR:-default}`
    substitution from `.env`.
  - `.env.example` at repo root documenting Postgres/Redis/Gemini/backend/frontend
    variables (all placeholder values).
- Verified all Milestone 1 acceptance criteria (see `docs/ROADMAP.md` Milestone 1 for
  the dated verification note): full Compose stack up/down cycle, backend `/health`,
  frontend placeholder page, Postgres/Redis readiness, backend standalone against
  `.venv`, frontend `npm run build`/`npm run dev` standalone.
- Updated `docs/DEVELOPMENT.md` with real run/test instructions for both the Compose
  path and the local (non-Docker) path, replacing the Milestone 0 placeholder content,
  plus a troubleshooting note for host port conflicts.
- Discovered and fixed a critical/high `npm audit` vulnerability in the initially
  chosen Next.js 14.2.15 by bumping to 14.2.35 (latest 14.x patch) and postcss to
  8.5.26 (latest patched 8.x) — resolves the critical Server Actions DoS issue.

### Files changed
- `docs/DECISIONS.md` (ADR-010–014 appended; "Open questions" section replaced)
- `docs/ROADMAP.md` (Milestone 1 marked COMPLETE with dated verification note)
- `docs/DEVELOPMENT.md` (rewritten: Compose instructions, local-run instructions,
  known issues)
- `docs/SESSION_LOG.md` (this entry)
- `backend/app/__init__.py`, `backend/app/main.py` (new)
- `backend/tests/__init__.py`, `backend/tests/test_health.py` (new)
- `backend/requirements.txt`, `backend/requirements-dev.txt` (new)
- `backend/Dockerfile`, `backend/.dockerignore` (new)
- `frontend/package.json`, `frontend/tsconfig.json`, `frontend/next.config.mjs`,
  `frontend/postcss.config.js`, `frontend/tailwind.config.ts`,
  `frontend/components.json` (new)
- `frontend/lib/utils.ts` (new)
- `frontend/app/globals.css`, `frontend/app/layout.tsx`, `frontend/app/page.tsx` (new)
- `frontend/Dockerfile`, `frontend/.dockerignore` (new)
- `docker-compose.yml`, `.env.example` (new)
- `frontend/node_modules/`, `frontend/package-lock.json`, `frontend/.next/` — installed
  locally (node_modules and .next are gitignored; package-lock.json is not and should
  be reviewed/committed alongside package.json)
- `.env` created locally for verification only — gitignored, not committed, contains
  only placeholder values copied from `.env.example`

### Tests run
- `backend`: `pytest -v` against `.venv` → 1 passed (`test_health_returns_ok`).
- `frontend`: `npm run build` → compiled successfully, type-checked, 2 static routes
  generated.
- Manual smoke tests (not automated): backend standalone via `uvicorn` + `curl
  /health`; frontend standalone via `npm run dev` + `curl /`; full Docker Compose
  stack up → `curl` backend/frontend, `pg_isready`, `redis-cli ping` → all passed;
  Compose stack torn down cleanly with `docker compose down`.

### Test results
All green. No failures. No known-broken code checked in.

### Decisions made
ADR-010 through ADR-014 in `docs/DECISIONS.md` (CI scope, RAG embedding model, auth
scope, repo visibility, frontend timing — see file for full rationale). Also an
in-session dependency choice, not elevated to an ADR since it's routine maintenance
rather than an architectural decision: pinned Next.js to 14.2.35 and postcss to 8.5.26
instead of the initially-drafted 14.2.15/8.4.47, after `npm audit` flagged a critical
DoS advisory fixed in later 14.x patches.

### Problems discovered
- Initial `frontend` dependency pins (`next@14.2.15`, `postcss@8.4.47`) had known
  vulnerabilities per `npm audit`; fixed within the 14.x/8.x lines without a major
  version bump (see Known issues below for what remains).
- `docker compose up` initially failed with a port-binding error on `3000` — caused by
  a leftover local `node` process from an earlier standalone `npm run dev` smoke test
  whose background job didn't fully terminate. Identified via
  `Get-NetTCPConnection`/`Get-Process` and stopped; not a bug in the project itself.
- Docker Desktop's daemon was not running at the start of verification and had to be
  launched and polled for readiness before `docker compose up` would work.

### Known issues
- `frontend`'s Next.js 14.2.35 (latest available 14.x patch) still has a handful of
  `npm audit` high-severity advisories that are only resolved by upgrading to Next
  15/16, which requires a React 19 upgrade and compatibility review — a stack-affecting
  change out of scope for Milestone 1. Documented in `docs/DEVELOPMENT.md` "Known
  issues". Needs an explicit decision before Phase 2 frontend work (Milestone 16)
  begins in earnest.
- No `.dockerignore`-level optimization or multi-stage Docker builds yet (e.g. backend
  image installs deps and copies source in one stage) — acceptable for a Milestone 1
  skeleton, worth revisiting if image size/build time becomes relevant later.

### Current project state
Milestone 0 and Milestone 1 both COMPLETE per `docs/ROADMAP.md`. A working, verified
local dev environment exists: `docker compose up -d --build` brings up Postgres
(pgvector-enabled), Redis, a FastAPI backend (`/health` only), and a Next.js frontend
(one placeholder page). Backend and frontend also run and test successfully outside
Docker. No application logic (data models, agents, SPE, LLM integration) exists yet.
Nothing has been committed to git yet — all work in Sessions 0–1 remains untracked in
the working tree; commits are only made when explicitly requested.

### Exact next step
Await explicit user instruction to begin **Milestone 2: Core data model & persistence
layer** (`docs/ROADMAP.md`, Phase 0). Do not start it, or any other milestone,
unprompted. When authorized: add SQLAlchemy + Alembic to `backend/requirements.txt`,
define models for every table listed in `docs/ARCHITECTURE.md` §5 (`incidents`,
`agent_executions`, `tool_calls`, `evidence`, `findings`, `hypotheses`,
`verification_results`, `recommended_actions`, `approvals`, `incident_reports`,
`runbook_chunks`), write initial Alembic migrations, enable the pgvector extension
(image already supports it as of Milestone 1), add a thin repository/DAO layer, and
write round-trip create/read pytest tests against the real Postgres container (not
mocked) per `CLAUDE.md` §10.
