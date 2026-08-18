# DEVELOPMENT.md — AI Incident Commander

**Status: Milestones 1–13 complete — MVP done.** A Docker Compose stack (Postgres with
pgvector, Redis, a FastAPI backend, a Next.js frontend skeleton) exists and has been
verified to build and run end to end. The backend has a full data model, Alembic
migrations, and a repository/DAO layer (see `docs/ARCHITECTURE.md` §5) backed by real
Postgres integration tests, a deterministic, in-memory Simulated Production
Environment (§8) for the N+1-query scenario, a provider-agnostic LLM boundary (§6)
with a Gemini implementation and a deterministic, network-free `MockProvider` (the
default — the whole project runs at ₹0 with zero Gemini configuration), and a
LangGraph orchestration graph (§3) whose full 12-node chain is now real end to end:
Triage (Milestone 6) → Logs/Metrics/Deployment Investigation (Milestone 7) → Root
Cause Analysis (Milestone 8) → the bounded disagreement gate (Milestone 5, verified
against Milestone 9) → Verification (Milestone 10) → Action Planner (Milestone 11,
LLM + deterministic safety rules — `docs/DECISIONS.md` ADR-026) → Human Approval
(Milestone 12, deterministic, zero LLM calls — ADR-027) → Final Report (Milestone 13,
LLM-backed for narrative prose only, structured record built entirely by application
code — ADR-028). Verified against one real, metered Gemini 2.5 Flash end-to-end run in
addition to the full mocked test suite — see "Real Gemini end-to-end run" below. What
remains is entirely Phase 2+ (additional scenarios, a real HTTP/WebSocket API, a
functional frontend, RAG, observability) — see `docs/ROADMAP.md`.

---

## Prerequisites

Confirmed available in the current dev environment:

- Python 3.11.9
- Node.js 24.15.0
- Docker 29.6.1
- Git 2.53.0

## Python virtual environment (`.venv`)

The backend uses an isolated virtual environment at the repo root, created with
Python's standard `venv` module. **Never install Python packages globally** — always
activate `.venv` first, or invoke `.venv`'s `python`/`pip` explicitly.

`.venv/` is listed in `.gitignore` and must never be committed.

### Creating it (already done for this repo, shown for reference / recreation)

```powershell
python -m venv .venv
```

### Activating it on Windows

**PowerShell** (the default shell in this environment):

```powershell
.venv\Scripts\Activate.ps1
```

If PowerShell blocks the script with an execution-policy error, run this once for your
user (does not require admin rights) and then retry activation:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

**Command Prompt (cmd.exe):**

```cmd
.venv\Scripts\activate.bat
```

**Git Bash / POSIX shell on Windows:**

```bash
source .venv/Scripts/activate
```

Once activated, the prompt is prefixed with `(.venv)`, and `python`/`pip` resolve to
the venv's copies. Deactivate with:

```powershell
deactivate
```

### Installing dependencies (from Milestone 1 onward)

Once `backend/requirements.txt` (or `pyproject.toml`) exists:

```powershell
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend\requirements.txt
```

Always install with the venv active (or via `.venv\Scripts\python.exe -m pip install
...` without activating) so dependencies stay isolated to this project and never touch
the system/global Python installation.

### Verifying isolation

```powershell
.venv\Scripts\python.exe -m pip list
```

Right after creation this should show only `pip` and `setuptools`. If you ever see
packages you didn't intend to install here, or a `python --version` outside an
activated venv is being used for project work, stop and re-check activation before
continuing.

---

## Environment variables

Copy `.env.example` to `.env` at the repo root and fill in real values. `.env` is
gitignored and must never be committed — only `.env.example` (placeholder values) is
tracked.

```powershell
Copy-Item .env.example .env
```

`LLM_PROVIDER` defaults to `mock` — `GEMINI_API_KEY`/`GEMINI_MODEL` are only read when
it's set to `gemini`, and can otherwise stay blank/default. See "LLM Provider" below.

`POSTGRES_HOST`/`POSTGRES_PORT` in `.env` control two *different* things depending on
context (see `docs/DECISIONS.md` ADR-017):
- For docker-compose.yml's `postgres` service, `POSTGRES_PORT` sets the **host-published**
  port (the `ports:` mapping) — change this if something else on your machine already
  uses 5432 (see Troubleshooting below).
- For the backend **container**, docker-compose.yml hardcodes `POSTGRES_HOST=postgres`
  and `POSTGRES_PORT=5432` (the internal Docker network address) regardless of what
  `.env` says — this always works and needs no configuration.
- For the backend running **outside** Docker (local `.venv`, `alembic`, `pytest`),
  `backend/app/config.py`'s `Settings` defaults to `postgres_host="localhost"` with no
  `.env` auto-load. If you changed `POSTGRES_PORT` in `.env` to work around a
  conflict, export it as a real shell env var before running `alembic`/`pytest`
  locally (see Troubleshooting).

---

## Running everything with Docker Compose

```powershell
docker compose up -d --build
```

This builds and starts four containers:

| Service | Port (host) | What it is |
|---|---|---|
| `postgres` | 5432 | `pgvector/pgvector:pg16` — Postgres 16, `vector` extension enabled by the initial migration |
| `redis` | 6379 | Redis 7 |
| `backend` | 8000 | FastAPI app; `GET /health` plus the DB models/repositories (no routes exposing them yet) |
| `frontend` | 3000 | Next.js skeleton, one placeholder page |

Verify it's up:

```powershell
curl http://localhost:8000/health   # {"status":"ok"}
curl http://localhost:3000/         # 200, placeholder page
docker compose exec postgres pg_isready -U incident_commander
docker compose exec redis redis-cli ping   # PONG
```

Stop and remove containers:

```powershell
docker compose down
```

(Data in the `postgres_data` named volume survives `down`; use `docker compose down -v`
to also discard it — there is nothing of value in it yet at this milestone.)

**Troubleshooting — port already in use:** if `docker compose up` fails with a
port-binding error like `ports are not available: ... bind: Only one usage of each
socket address ...`, another process on the host is already using that port (commonly
a `next dev`/`uvicorn` process left running from local, non-Docker development). Find
and stop it (on Windows: `Get-NetTCPConnection -LocalPort <port>` to find the owning
process ID, then `Stop-Process -Id <id>`), then retry.

**Troubleshooting — port 5432 auth failures with a local Postgres install:** if you
have PostgreSQL installed natively on Windows, it may already be listening on
`0.0.0.0:5432`, and Docker's own port mapping may only be reachable via a different
address family (IPv6 `::`) — connections to `localhost:5432` can then land on the
*wrong* server, producing a confusing
`password authentication failed for user "incident_commander"` even though the
Docker container's credentials are correct. Check with
`Get-NetTCPConnection -LocalPort 5432 | Select LocalAddress,OwningProcess` — if you
see two different owning processes, this is what's happening. Fix by changing
`POSTGRES_PORT` in your local `.env` to a free port (e.g. `55432`) — this only changes
the *host-published* port (see Environment variables above); the backend container is
unaffected. Then export the same value when running `alembic`/`pytest` locally, e.g.
(PowerShell):

```powershell
$env:POSTGRES_PORT = "55432"
```

---

## Running the backend locally without Docker (faster iteration)

```powershell
.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements-dev.txt
cd backend
uvicorn app.main:app --reload
```

`requirements-dev.txt` includes `requirements.txt` plus `pytest`/`httpx` for testing.
For a container-only install, use `requirements.txt` alone.

Run tests (requires the `postgres` container running — see below):

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest -v
```

---

## Database migrations (Alembic)

Migrations live in `backend/alembic/`. `backend/alembic/env.py` reads the DB URL from
`app.config.Settings` (the same source of truth the app uses) rather than a hardcoded
value in `alembic.ini`, so it always targets whatever `POSTGRES_HOST`/`POSTGRES_PORT`
your environment resolves to.

Start Postgres first (either the full stack or just this service):

```powershell
docker compose up -d postgres
```

Then, from `backend/` with the venv active:

```powershell
alembic upgrade head              # apply all migrations
alembic current                   # show the currently applied revision
alembic downgrade base            # roll back everything (drops all tables)
alembic revision --autogenerate -m "description"   # generate a new migration from model changes
```

After `--autogenerate`, always review the generated script before applying it —
Alembic does not reliably autogenerate `DROP TYPE` statements for Postgres native
enums used by dropped/changed columns, which breaks a later `downgrade` → `upgrade`
cycle with `type "..." already exists`. The initial migration
(`227ab4ca473c_initial_schema.py`) adds these explicitly in `downgrade()` — follow that
pattern for any new enum types. Autogenerate also doesn't detect *adding a value* to
an existing enum at all (it only diffs table/column shape) — write
`op.execute("ALTER TYPE ... ADD VALUE IF NOT EXISTS '...'")` by hand (see
`defa7817b599_add_action_planner_fields.py` for `AgentName.ACTION_PLANNING`); Postgres
has no `DROP VALUE`, so such a migration's `downgrade()` cannot truly reverse that one
statement and should say so explicitly rather than pretending to.

Inside Docker, the backend image includes `alembic/` and `alembic.ini`, so migrations
can also be run in the container (always targets `postgres:5432` on the internal
network, regardless of host port config):

```powershell
docker compose exec backend python -m alembic upgrade head
```

### Repository / DAO layer

`backend/app/repositories/` has one class per aggregate (`IncidentRepository`,
`AgentExecutionRepository`, `EvidenceRepository`, `FindingRepository`,
`HypothesisRepository`, `ActionRepository`, `ReportRepository`, `RunbookRepository`).
Each takes a SQLAlchemy `Session` in its constructor — instantiate directly in scripts
or tests, e.g.:

```python
from app.db.session import SessionLocal
from app.repositories.incident_repository import IncidentRepository

with SessionLocal() as session:
    repo = IncidentRepository(session)
    incident = repo.create(title="...", raw_trigger={...})
    session.commit()
```

---

## Simulated Production Environment (SPE)

`backend/app/spe/` generates the N+1 scenario entirely in memory — no database, no
Docker Compose service needed. See `docs/ARCHITECTURE.md` §8 for the scenario timeline
and design.

Inspect the generated data manually (from `backend/`, venv active):

```powershell
python -m app.spe
```

Prints the deployment record, a few sample log lines from each phase of the timeline,
and baseline-vs-degraded metric values.

There is no separate "reset" command — the scenario is never persisted, so there is
nothing to clean up. To regenerate, either construct a new instance or call
`.reset(seed=...)` on an existing one:

```python
from app.spe.n_plus_one import NPlusOneScenario

scenario = NPlusOneScenario()        # default seed (42), deterministic
scenario = NPlusOneScenario(seed=7)  # a specific seed, still deterministic
scenario.reset()                     # regenerate with the same seed (identical data)
scenario.reset(seed=99)              # regenerate with a new seed (different data)
```

Run just the SPE tests:

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest tests/test_spe_generation.py tests/test_spe_metrics_correlation.py tests/test_spe_logs_correlation.py tests/test_spe_queries.py -v
```

---

## LLM Provider

`backend/app/llm/` is the provider-agnostic LLM boundary (`LLMProvider`
Protocol) with two implementations — see `docs/ARCHITECTURE.md` §6.

### Running entirely in mock mode (default, no API key, ₹0)

Do nothing — this is the default. `LLM_PROVIDER` defaults to `mock`, and
`MockProvider` requires no key and makes no network calls:

```python
from app.llm import get_llm_provider

provider = get_llm_provider()   # MockProvider, using default Settings()
response = provider.generate_text("what happened to checkout-service?")
print(response.text)   # deterministic -- same prompt always returns the same text
```

Every test in `backend/tests/test_llm_*.py` runs this way — none require a
`GEMINI_API_KEY` or network access. Confirm with Docker/network unavailable:

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest tests/test_llm_mock_provider.py tests/test_llm_provider_selection.py tests/test_llm_gemini_provider.py -v
```

(`test_llm_gemini_provider.py` exercises `GeminiProvider` too, but only against
monkeypatched fakes of the `google-genai` SDK — it never makes a real request.)

### Switching to real Gemini

1. Get a free-tier key from https://aistudio.google.com/.
2. In `.env`: set `LLM_PROVIDER=gemini` and `GEMINI_API_KEY=<your key>`.
   `GEMINI_MODEL` defaults to `gemini-2.0-flash`; override if you want a
   different model.
3. `get_llm_provider()` now returns a `GeminiProvider` that makes real
   (metered, free-tier) API calls.

A one-off manual check that the provider itself works:

```powershell
.venv\Scripts\Activate.ps1
cd backend
python -c "from app.llm import get_llm_provider; print(get_llm_provider().generate_text('Say hello in five words.').text)"
```

**Never commit a real API key.** `GEMINI_API_KEY` lives only in your local,
gitignored `.env` — `.env.example` only ever has placeholder/blank values. Never paste
a real key into this file or any other tracked file.

### Real Gemini smoke test for the Triage Agent (Milestone 6+)

`backend/tests/test_triage_agent_gemini_integration.py` is a real integration test —
it makes one real, metered Gemini call. It is **not** part of the default test suite:
it's marked `@pytest.mark.integration` and automatically `skip`s unless a real
`GEMINI_API_KEY` is set in the environment (not just present in `.env` — `.env` isn't
auto-loaded, see "Environment variables" above; export it or otherwise put it in the
process environment).

```powershell
.venv\Scripts\Activate.ps1
cd backend
$env:GEMINI_API_KEY = "<your key>"          # PowerShell; never commit this
$env:LLM_PROVIDER = "gemini"                 # optional -- this test builds its own GeminiProvider directly
pytest tests/test_triage_agent_gemini_integration.py -v -m integration
```

Every other agent's real-Gemini integration test (once later milestones add agents)
should follow the same pattern: skip-by-default on missing key, `integration` marker,
one real call, never in the default `pytest` run.

---

## LangGraph orchestration skeleton

`backend/app/graph/` — see `docs/ARCHITECTURE.md` §3 for the full graph shape, state
schema, loop-bound semantics, and checkpointing approach. No Gemini/network required
by default (every real node uses `MockProvider` by default via `get_llm_provider()`),
but running the graph **does** need Postgres up (`docker compose up -d postgres`) --
as of Milestone 11, `triage`, all three investigation branches, `rca`, `verification`,
and `action_planning` are real agents that each persist an `AgentExecution` row per
call. If Postgres is unreachable or `incident_id` doesn't reference a real `Incident`
row, each real node degrades gracefully instead of crashing (`triage_error`/
`BranchResult(status=FAILED)`/`rca_error`/`verification_error`/
`action_planning_error` respectively — see `docs/ARCHITECTURE.md` §3) — but a
*meaningful* run needs a real `Incident` row first (see below).

Run all the graph tests (Postgres required):

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest tests/test_graph_construction.py tests/test_graph_execution.py tests/test_graph_investigation.py tests/test_graph_disagreement_loop.py tests/test_graph_failure_handling.py tests/test_graph_checkpointing.py tests/test_graph_triage_integration.py tests/test_graph_rca_integration.py tests/test_graph_verification_integration.py tests/test_graph_action_planning_integration.py -v
```

Manually run the graph against a real incident and inspect the result. Use
`candidate-search-service` (the only service the N+1 scenario, Milestone 3, has real
data for) to see real evidence retrieved rather than empty branches:

```powershell
.venv\Scripts\Activate.ps1
cd backend
python -c "import uuid; from app.db.session import SessionLocal; from app.repositories.incident_repository import IncidentRepository; from app.graph import run_incident_workflow, IncidentState; s = SessionLocal(); i = IncidentRepository(s).create(title='manual test', raw_trigger={'service': 'candidate-search-service'}); s.commit(); r = run_incident_workflow(IncidentState(incident_id=i.id, raw_trigger={'service': 'candidate-search-service'})); print(r.status); print(r.incident_context); [print(b, getattr(r, f'{b}_result').finding, len(getattr(r, f'{b}_result').evidence_ids)) for b in ('logs','metrics','deployment')]; print('hypotheses:', [(h.description, h.confidence, len(h.supporting_evidence_ids)) for h in r.hypotheses]); vr = r.verification_result; print('verification:', vr.status if vr else None, vr.confirmed if vr else None, len(vr.observation_ids) if vr else 0); [print('action:', a.action, a.risk_level, a.requires_human_approval, a.confidence) for a in r.recommended_actions]; print(r.final_report.summary)"
```

Force specific routing paths via the test-only control fields on `IncidentState`
(`app/graph/state.py` — real agents will never read these, they exist only because no
real human-approval agent produces real approval decisions yet; `rca`, `verification`,
and `action_planning` all always run for real even under
`force_low_confidence_until_iteration` -- only the *routing* confidence/behavior is
overridden afterward (verification is skipped entirely only when `state.disagreement`
is still `True` at the point the gate routes to it, and action_planning only calls the
LLM when verification actually `CONFIRMED` a hypothesis -- see
`app.graph.nodes.make_rca_node` / `make_verification_node` / `make_action_planning_node`):

```python
IncidentState(incident_id=..., raw_trigger={...}, force_branch_failures=["deployment"])
IncidentState(incident_id=..., raw_trigger={...}, force_low_confidence_until_iteration=1)
```

### Investigation agents and SPE tools (Milestone 7)

`backend/app/tools/spe_tools.py` — typed, validated, limited wrappers over the SPE's
`ScenarioEnvironment` (§8); `backend/app/agents/{logs,metrics,deployment}_investigation.py`
— see `docs/ARCHITECTURE.md` §3 "Investigation agents" for the full design (shared
`Finding` schema, evidence-citation-label validation, per-agent tool/prompt design).

Run just the per-agent unit tests (real Postgres + the real SPE, `MockProvider` for
the LLM boundary only — no mocking the database or the SPE):

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest tests/test_spe_tools.py tests/test_logs_investigation_agent.py tests/test_metrics_investigation_agent.py tests/test_deployment_investigation_agent.py -v
```

**Testing a full, coherent multi-agent run:** generic `MockProvider` auto-fill
produces random-but-valid values with no guarantee of a matching service name or of
confidence landing above/below a threshold — fine for one call in isolation, useless
for a graph-level test that needs the *whole run* (triage + 3 investigation agents +
rca, 5 separate LLM calls) to reliably reach a specific path. `tests/conftest.py`'s
`coherent_provider` fixture returns a `MockProvider` subclass that recognizes which
schema each call asks for (`TriageResult` / `FindingContent` / `RCAResultContent`) and
returns internally-consistent, realistic data for each — use it (with the
`real_incident_id` fixture) for any new graph-level test that needs branches to
reliably succeed:

```python
def test_something(real_incident_id, coherent_provider):
    result = run_incident_workflow(
        IncidentState(incident_id=real_incident_id, raw_trigger={"service": "..."}),
        llm_provider=coherent_provider(finding_confidence=0.9),
    )
```

### Root Cause Analysis agent (`app/agents/rca.py`, Milestone 8)

See `docs/ARCHITECTURE.md` §3 "Root Cause Analysis Agent" for the full design
(bounded evidence package built only from already-persisted, already-cited
`Finding`/`Evidence` rows; evidence-citation-label validation reusing ADR-022;
deterministic confidence clamp/derivation, ADR-024).

Run just the RCA agent unit tests (real Postgres + real, persisted Findings/Evidence
set up via the real Milestone 7 investigation agents, `MockProvider` for the LLM
boundary only):

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest tests/test_rca_agent.py tests/test_graph_rca_integration.py -v
```

### Verification agent (`app/agents/verification.py`, Milestone 10)

See `docs/ARCHITECTURE.md` §3 "Verification Agent" for the full design (fixed,
6-observation deployment/metrics verification procedure re-queried fresh from the SPE
via the reused `app.tools.spe_tools` wrappers; evidence-citation-label validation
reusing ADR-022; status/confidence consistency enforcement, ADR-025) and "RCA evidence
vs. verification observations" for why these are two distinct evidence chains, not one.

Run just the verification agent unit tests (real Postgres + the real SPE, `MockProvider`
for the LLM boundary only):

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest tests/test_verification_agent.py tests/test_graph_verification_integration.py -v
```

### Action Planner (`app/agents/action_planner.py`, Milestone 11)

See `docs/ARCHITECTURE.md` §3 "Action Planner" for the full design and
`docs/DECISIONS.md` ADR-026 for why this agent uses `LLMProvider` (a documented
exception to CLAUDE.md §4's "deterministic service" default) and why
`recommended_actions` gained four new columns. In short: the LLM is only ever called
when verification `CONFIRMED` a hypothesis; every other case (REJECTED,
INCONCLUSIVE, or no viable hypothesis at all) escalates deterministically with zero
LLM calls, and `requires_human_approval`/the persisted `confidence` ceiling are both
computed by application code, never taken from the model.

Run just the Action Planner unit tests (real Postgres, `MockProvider` for the LLM
boundary only):

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest tests/test_action_planner.py tests/test_graph_action_planning_integration.py -v
```

### Human Approval (`app/services/approval_service.py`, Milestone 12)

See `docs/ARCHITECTURE.md` §3 "Human Approval" and `docs/DECISIONS.md` ADR-027. Zero
LLM calls — a deterministic service, not an agent, so its tests never need a
`MockProvider`/`GEMINI_API_KEY` at all.

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest tests/test_approval_service.py tests/test_graph_human_approval_integration.py -v
```

### Final Report agent (`app/agents/report.py`, Milestone 13)

See `docs/ARCHITECTURE.md` §3 "Final Report Agent" and `docs/DECISIONS.md` ADR-028.
The LLM is asked for one field, `narrative: str`, only — the persisted
`structured_summary` is built entirely by deterministic code from already-persisted
state, never from the model's response.

```powershell
.venv\Scripts\Activate.ps1
cd backend
pytest tests/test_report_agent.py tests/test_graph_report_integration.py -v
```

### Real Gemini end-to-end run (full 12-node graph)

A one-off manual check of the *entire* graph against real Gemini — not part of the
default test suite, not a `pytest` file (no automated real-API test exists for the
full graph; only Triage has one, "Real Gemini smoke test" above). Requires Postgres up
and a real `GEMINI_API_KEY` in the process environment (see "Switching to real Gemini"
above):

```powershell
.venv\Scripts\Activate.ps1
cd backend
$env:GEMINI_API_KEY = "<your key>"     # never commit this
$env:GEMINI_MODEL = "gemini-2.5-flash" # .env.example's default (gemini-2.0-flash) is stale -- see Known issues
$env:LLM_PROVIDER = "gemini"
python
```

```python
import time, uuid
from app.db.session import SessionLocal
from app.repositories.incident_repository import IncidentRepository
from app.graph import IncidentState, run_incident_workflow
from app.llm import get_llm_provider
from app.spe.n_plus_one import NPlusOneScenario
from app.services.approval_service import ApprovalDecisionRequest
from app.db.models import ApprovalDecision

with SessionLocal() as s:
    incident = IncidentRepository(s).create(
        title="manual e2e", raw_trigger={"service": "candidate-search-service", "severity": "high"}
    )
    s.commit()
    incident_id = incident.id

state = IncidentState(
    incident_id=incident_id,
    raw_trigger={"service": "candidate-search-service", "severity": "high"},
    approval_decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED),
)
result = run_incident_workflow(state, llm_provider=get_llm_provider(), scenario=NPlusOneScenario())
print(result.status, result.final_report.narrative)

# clean up afterward -- this is a manual smoke check, not a fixture
with SessionLocal() as s:
    incident = IncidentRepository(s).get(incident_id)
    if incident:
        s.delete(incident)
        s.commit()
```

Last run (2026-08-18, `gemini-2.5-flash`, post investigation-agent-telemetry-fix —
see Known issues): `WorkflowStatus.COMPLETE`, 8/8 `AgentExecution`s `SUCCEEDED`, 16
`ToolCall`s, 32 `Evidence` rows, 3 hypotheses, `VerificationStatus.CONFIRMED` at 1.0
confidence, `LOW`-risk rollback recommendation, `APPROVED`, 84.17s end-to-end latency,
**20,238 prompt / 3,013 completion / 30,800 total Gemini tokens** (the first complete,
correctly-instrumented count — see Known issues for why an earlier run's numbers are
an undercount). Verified directly against Postgres via raw SQL, not just the ORM, that
the persisted `incident_reports` row and its full chain of referenced rows exist and
are internally consistent; the incident was deleted afterward.

---

## Running the frontend locally without Docker

```powershell
cd frontend
npm install
npm run dev      # http://localhost:3000
npm run build    # production build + type check
```

Node 18.18+ is required by Next.js 14; this environment has Node 24, which works.

---

## Known issues

- `frontend`'s pinned Next.js version (14.2.35, the latest 14.x patch) still carries a
  handful of `npm audit`-flagged high-severity advisories that are only fixed by
  upgrading to Next 15/16 — a major version bump requiring a React 19 upgrade and
  compatibility review. Not fixed in Milestone 1 because it's a stack-affecting change
  beyond this milestone's scope (see `CLAUDE.md` Change Control) and this is a
  local-only dev skeleton, not a deployed service. Track as a follow-up decision, not
  a bug to silently fix.
- No `GEMINI_API_KEY` is available in this development environment, so `GeminiProvider`
  has never been exercised against the real Gemini API — only against monkeypatched
  fakes of the `google-genai` SDK (`backend/tests/test_llm_gemini_provider.py`). The
  code path (request construction, response/error normalization) is fully covered;
  the *live* smoke test from `docs/ROADMAP.md` Milestone 4's acceptance criteria is
  not. Run the one-off check in "LLM Provider" → "Switching to real Gemini" above once
  a key is available, and update `docs/ROADMAP.md` accordingly.
- `GeminiProvider` construction (`genai.Client(...)`) takes ~0.7s per instance on this
  machine (local overhead — TLS context/cert-store setup, not a network call; verified
  by timing repeated constructions after the SDK is already imported). Noticeable
  across `test_llm_gemini_provider.py`'s ~10 provider constructions (whole file still
  runs in a few seconds) but not worth optimizing at this milestone's scale.
- `langgraph`'s dependency chain pulls in `langchain-core` and `langsmith` (LangGraph
  is built on langchain-core's primitives; no LangChain chain/agent abstractions are
  used anywhere in this repo). LangSmith tracing requires an explicit opt-in
  (`LANGCHAIN_TRACING_V2`/`LANGSMITH_API_KEY`, neither set here) and is documented as
  off by default — graph tests were not run under a packet-level network monitor to
  independently verify zero outbound calls, only confirmed by running with zero Docker
  containers up and the expected/default (untraced) configuration.
- `AgentExecution.started_at` (Postgres `server_default=func.now()`, transaction-start
  time) and `.finished_at` (Python `datetime.now(timezone.utc)`, set by
  `mark_succeeded`/`mark_failed`) come from two different clock sources — the Postgres
  container's clock and the host Python process's clock. Observed a few milliseconds
  of skew between them on a real persisted triage row (`finished_at` very slightly
  *before* `started_at`) — harmless (nothing depends on their relative order; both are
  still individually accurate to their own source), pre-existing in the Milestone 2
  schema design, not introduced by Milestone 6. Not worth a schema change to unify the
  clock source at this scale.
- Live Gemini smoke test not run for the RCA agent (Milestone 8) — no
  `GEMINI_API_KEY` in this environment; same documented limitation as Milestones 4/6/7,
  and RCA uses the exact same `LLMProvider.generate_structured` code path triage's
  existing `@pytest.mark.integration` test already exercises live.
- `TriageResult.investigation_plan` still doesn't gate which investigation branches
  run, and RCA's own `RCAResultContent.disagreement` field is generated and persisted
  in the `ToolCall` audit trail but never read by `disagreement_gate_node` (which
  remains completely unchanged, deterministic, and based only on `len(findings)` /
  `overall_confidence` — see ADR-024). Both are intentional, not gaps introduced by
  this milestone.
- Live Gemini smoke test not run for the Verification agent (Milestone 10) — no
  `GEMINI_API_KEY` in this environment; same documented limitation as Milestones
  4/6/7/8, and verification uses the exact same `LLMProvider.generate_structured` code
  path triage's existing `@pytest.mark.integration` test already exercises live.
- Verification's `REJECTED`/`INCONCLUSIVE` statuses both persist as
  `VerificationOutcome.REFUTED` (the existing DB enum has no third value), and
  `verification_result_evidence_links` has no supporting-vs-contradicting distinction
  (unlike `hypothesis_evidence_links`) — the full-fidelity 3-state status and the
  supporting/contradicting split are preserved in `IncidentState`/the `ToolCall` audit
  trail, not queryable directly from those two columns/tables via plain SQL. Deliberate
  (`docs/DECISIONS.md` ADR-025, no schema changes made this milestone), not an
  oversight — flagging here so a future reviewer doesn't "fix" it without reading the
  ADR first.
- Live Gemini smoke test not run for the Action Planner (Milestone 11) — no
  `GEMINI_API_KEY` in this environment; same documented limitation as Milestones
  4/6/7/8/10, and the Action Planner uses the exact same `LLMProvider.generate_structured`
  code path triage's existing `@pytest.mark.integration` test already exercises live.
- The Action Planner is now LLM-backed, a documented exception to CLAUDE.md §4's
  default ("deterministic service... unless a specific, documented reason emerges to
  change that") — see `docs/DECISIONS.md` ADR-026 for the explicit instruction that
  triggered it. Not an oversight or scope creep; flagging here so a future reviewer
  has the pointer to the recorded reasoning.
- **Resolved:** the Logs/Metrics/Deployment investigation agents made a real
  `LLMProvider.generate_structured` call for their `Finding` but never persisted it as
  its own `ToolCall` (unlike Triage/RCA/Verification/Action Planning, which all do) —
  so that call's model name and `LLMUsage` (prompt/completion/total tokens) were never
  written to the database, only its SPE query was. Discovered while reviewing metrics
  from a real end-to-end Gemini run against `NPlusOneScenario` (the run itself
  succeeded — Triage → Logs/Metrics/Deployment → RCA → Verification `CONFIRMED` (0.9
  confidence) → Action Planning → Human Approval `APPROVED` → Final Report, 7/7
  `AgentExecution`s `SUCCEEDED` — the gap only affected the *token-usage totals*
  measured from persisted data afterward, not the investigation itself). **That run's
  own reported aggregate token counts (15,880 prompt / 2,143 completion / 23,742
  total) remain an undercount from before this fix** — 3 of the incident's 7 real
  Gemini calls had no persisted usage at the time, and are not being retroactively
  recomputed or fabricated; they're documented as an observation, not corrected
  numbers. Fixed by adding the same `add_tool_call(tool_name="llm.generate_structured",
  ...)` call every other real agent already makes, timed with the same
  `time.monotonic()` pattern each of those agents already uses — see
  `docs/ARCHITECTURE.md`'s Investigation agents section and `docs/SESSION_LOG.md` for
  the full fix. No schema change, no prompt/schema/routing change. **Update
  (Milestone 13):** a second real Gemini end-to-end run was performed after this fix
  (and after Final Report became real too) and produced complete, correctly
  instrumented totals for the first time — 20,238 prompt / 3,013 completion / 30,800
  total tokens across all 8 real Gemini calls — see "Real Gemini end-to-end run"
  above. The first run's numbers above remain documented as an undercount, not
  retroactively corrected.
- `AgentName.ACTION_PLANNING` was added to the Postgres `agent_name` enum via
  `ALTER TYPE ... ADD VALUE` (migration `defa7817b599`), which Postgres cannot
  reverse without recreating the whole enum type — that migration's `downgrade()`
  intentionally leaves the value in place rather than faking reversibility (see the
  migration's own docstring and ADR-026). `AgentName.REPORT_GENERATION` (migration
  `cdfd0ba5d16a`, Milestone 13) has the same one-way `downgrade()`, same reason.
- `.env.example`/`app/config.py`'s `GEMINI_MODEL` default (`gemini-2.0-flash`) is
  confirmed stale — Google returns `404 NOT_FOUND` for it (`This model
  models/gemini-2.0-flash is no longer available. Please update your code to use
  models/gemini-3.6-flash...`). `gemini-2.5-flash` was confirmed working via both the
  Triage smoke test and the full real end-to-end run documented above. Not changed in
  `.env.example`/`config.py` as part of this milestone (no file-modification of the
  tracked default was in scope) — override with `$env:GEMINI_MODEL` as shown above
  until a future session updates the tracked default deliberately.
- **MVP is complete (Milestones 1–13) but has no HTTP trigger.** The original MVP
  definition (`docs/ROADMAP.md`) said "triggered via API" — that was never built. The
  full 12-node graph, including the real end-to-end Gemini run documented above, is
  only reachable from Python code (`run_incident_workflow`) and the test suite; the
  backend still only exposes `GET /health` over HTTP. A real API/WebSocket surface is
  Milestone 15 (Phase 2), not part of this MVP. Flagging explicitly rather than letting
  "MVP complete" read as "there's a working product to click through" — there isn't
  one yet.
- No frontend functionality exists beyond the Milestone 1 placeholder page — out of
  scope for every milestone through 13 by explicit instruction each time; a functional
  frontend is Milestone 16 (Phase 2, depends on Milestone 15's API).
