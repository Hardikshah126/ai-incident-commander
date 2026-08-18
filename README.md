# AI Incident Commander

An evidence-grounded, multi-agent production incident investigation system built on
LangGraph and Postgres. Given a simulated production incident, a chain of specialized
agents triages it, investigates logs/metrics/deployments in parallel, generates
competing root-cause hypotheses, independently re-verifies the leading hypothesis
against fresh observations, and plans a risk-tagged remediation — with every step
persisted, auditable, and gated behind human approval before anything is treated as
"executed." No step is allowed to fabricate evidence, and the system never performs a
real production action.

> **Project status:** MVP complete — all 13 Phase 0/1 roadmap milestones are done (see
> [`docs/ROADMAP.md`](docs/ROADMAP.md)). Every one of the 12 graph nodes described
> below is real and tested end to end: Triage → parallel investigation → RCA →
> verification → risk-tagged action planning → a real, persisted human approval
> decision → a real, persisted, LLM-authored final report. Verified against both the
> full mocked test suite and one real, metered Gemini end-to-end run (see
> [Resume-Relevant Metrics](#resume-relevant-metrics)). What's genuinely not built yet
> — an HTTP API to trigger an investigation, a functional frontend, additional
> scenarios, RAG — is listed honestly in [Limitations](#limitations) and
> [Roadmap](#roadmap), not glossed over.

---

## Key Features

- **LangGraph multi-agent orchestration** — a single typed state object
  (`IncidentState`) threaded through a 12-node graph with structurally parallel
  fan-out, a bounded retry loop, and process-local checkpointing.
- **Three parallel investigation agents** — Logs, Metrics, and Deployment
  investigation run as independent, structurally parallel graph branches, each with
  its own persisted `AgentExecution` and independent failure isolation.
- **A deterministic, seedable Simulated Production Environment** — an in-memory
  scenario generator (N+1 database query regression) that produces internally
  correlated logs, metrics, and a deployment event; agents query it through typed
  tools, never directly.
- **Gemini integration behind a provider abstraction** — every agent depends on an
  `LLMProvider` protocol, not a concrete SDK; a deterministic, network-free
  `MockProvider` is the default so the whole project runs and tests at zero cost.
- **Evidence-grounded findings, not free-form text** — every LLM call returns a
  validated Pydantic schema, and every evidence citation is checked against what was
  actually retrieved before it's trusted.
- **Competing root-cause hypotheses** — the RCA agent is explicitly instructed to
  produce multiple candidate explanations, not converge on one.
- **A bounded disagreement / re-investigation loop** — a deterministic gate (no LLM
  call) decides whether evidence is sufficient and confidence is high enough to
  proceed, or loops back to investigation with a hard iteration cap.
- **Independent, deterministic-first verification** — the Verification agent
  re-queries the production environment directly and computes objective before/after
  relationships in plain Python before ever asking the LLM to interpret them.
- **Risk-aware action planning with hard safety gates** — a remediation is only ever
  proposed for a *confirmed* hypothesis, and every approval-relevant decision
  (risk-based approval requirement, confidence ceiling) is computed by application
  code, never the model.
- **A real, persisted human approval gate** — a deterministic service (zero LLM calls)
  records an explicit APPROVED/REJECTED decision against the actual recommended
  action; a decision is immutable once made, and nothing is ever auto-approved.
- **An LLM-authored final report, structurally incapable of self-corruption** — the
  model is asked for exactly one field, narrative prose; the entire persisted,
  queryable structured record is built by application code directly from
  already-validated state, never read back from the model's response.
- **PostgreSQL persistence as the sole source of truth** — 14 tables covering the
  full investigation lifecycle, with real Alembic migrations and repository-layer
  access (no ORM objects handed to the graph directly).
- **Full auditability** — every agent call, every tool call, every piece of evidence,
  and every hypothesis/verification/action is a row in Postgres, joinable back to
  the exact `AgentExecution` that produced it.
- **Failure isolation, everywhere** — every real agent has an explicit, tested
  failure path that degrades the workflow gracefully instead of crashing it or
  silently reporting success.
- **Structured Pydantic outputs at every agent boundary** — raw LLM text is never
  trusted as application state.

---

## Architecture

```mermaid
flowchart TD
    Incident["Incident trigger<br/>(raw_trigger payload)"] --> Triage

    subgraph Orchestration["LangGraph Orchestrator — backend/app/graph"]
        direction TB
        Triage["Triage Agent"]
        Logs["Logs Investigation"]
        Metrics["Metrics Investigation"]
        Deploy["Deployment Investigation"]
        Agg["Evidence Aggregation"]
        RCA["Root Cause Analysis<br/>(competing hypotheses)"]
        Gate{"Disagreement /<br/>Confidence Gate"}
        Reinvestigate["prepare_reinvestigation"]
        Verify["Verification Agent"]
        Plan["Action Planner"]
        Approval["Human Approval<br/>(deterministic, zero LLM calls)"]
        Report["Final Report<br/>(LLM narrative + deterministic record)"]

        Triage --> Logs & Metrics & Deploy
        Logs & Metrics & Deploy --> Agg
        Agg --> RCA --> Gate
        Gate -->|"insufficient confidence<br/>(bounded retries)"| Reinvestigate
        Reinvestigate --> Logs & Metrics & Deploy
        Gate -->|"confident, sufficient evidence"| Verify --> Plan --> Approval --> Report
    end

    Logs -.->|typed tool calls| Tools
    Metrics -.->|typed tool calls| Tools
    Deploy -.->|typed tool calls| Tools
    Verify -.->|fresh, targeted re-query| Tools
    Tools["Typed SPE Tools<br/>query_logs / query_metrics / query_deployments"] -.-> SPE["Simulated Production Environment<br/>in-memory, deterministic, seeded"]

    Triage -.-> Provider
    Logs -.-> Provider
    Metrics -.-> Provider
    Deploy -.-> Provider
    RCA -.-> Provider
    Verify -.-> Provider
    Plan -.-> Provider
    Report -.-> Provider
    Provider["LLMProvider boundary<br/>MockProvider (default) or GeminiProvider"]

    Orchestration -.->|every step persisted| DB[("PostgreSQL<br/>source of truth")]

    classDef llm fill:#dbe9ff,stroke:#3b5bdb,color:#1a1a1a;
    classDef det fill:#d9f2d9,stroke:#2f9e44,color:#1a1a1a;
    class Triage,Logs,Metrics,Deploy,RCA,Verify,Plan,Report llm;
    class Agg,Gate,Reinvestigate,Approval det;
```

**Legend:** blue = LLM-powered stage, green = deterministic application code (no LLM
call). Every node in this diagram is real — there are no remaining stubs. `Approval`
is deterministic (it records a decision, it never reasons); `Report` is LLM-powered
for its narrative prose only — the persisted structured record next to that narrative
is built entirely by deterministic code (see
[Evidence & Safety Architecture](#evidence--safety-architecture)). This mirrors the
actual node implementations in
[`backend/app/graph/nodes.py`](backend/app/graph/nodes.py) — see
[`docs/ARCHITECTURE.md` §3](docs/ARCHITECTURE.md#3-agent-graph-langgraph) for the full
design notes behind each edge.

---

## How It Works

1. **Incident intake** — a caller supplies a `raw_trigger` payload (currently via
   Python/tests, e.g. `run_incident_workflow(IncidentState(...))` — see
   [Limitations](#limitations)) and an `Incident` row is created in Postgres.
2. **Triage** (LLM) — classifies severity and the affected service from the raw
   trigger alone. It never diagnoses a cause — its schema has no root-cause field —
   and it plans which areas to investigate.
3. **Parallel investigation** (LLM + tools, ×3) — Logs, Metrics, and Deployment
   investigation run as independent graph branches. Each queries the simulated
   production environment through a typed, bounded tool wrapper, then asks the LLM
   to interpret only the evidence actually retrieved.
4. **Evidence persistence** (deterministic) — every retrieved log line, metric
   summary, and deployment event is written to Postgres as an `Evidence` row
   *before* the LLM ever reasons over it, linked to the `ToolCall` that fetched it.
5. **Root-cause hypothesis generation** (LLM) — the RCA agent reads the three
   investigation agents' persisted findings (never queries the SPE itself) and
   produces multiple competing hypotheses, each with its own evidence citations and
   confidence.
6. **Disagreement / re-investigation** (deterministic) — a gate with no LLM call
   checks whether there are enough findings and high enough confidence to proceed.
   If not, the graph loops back to investigation with a hard, configurable iteration
   cap — it can never loop forever.
7. **Targeted verification** (LLM + tools) — the highest-confidence *viable*
   hypothesis is independently tested: the Verification agent re-queries the
   production environment fresh (deployment timing, query-volume amplification, DB
   connection saturation, latency/error trends), computes the before/after
   relationships in plain Python, and only then asks the LLM to interpret those
   already-computed facts into a `CONFIRMED` / `REJECTED` / `INCONCLUSIVE` verdict.
8. **Action planning** (LLM + deterministic safety rules) — a remediation is
   proposed *only* if verification actually confirmed a hypothesis; every other
   outcome deterministically escalates to a human with zero LLM calls. Whether the
   action requires approval, and how confident the system is allowed to claim to be,
   are both computed by application code, never the model.
9. **Human approval** (deterministic, zero LLM calls) — a service loads the actual
   recommended action, verifies it belongs to this incident and that verification
   confirmed a hypothesis, then records an explicit human APPROVED/REJECTED decision.
   With no decision supplied it stays PENDING — never auto-approved. Once decided, a
   decision is immutable: a later call always returns the original, never a
   contradiction.
10. **Final report** (LLM for narrative prose, deterministic for everything audited) —
    the model is asked for exactly one field, a natural-language narrative; the
    persisted, queryable `structured_summary` answering what/when/which service/
    evidence/hypotheses considered/why preferred/contradicting evidence/confidence/
    recommended action/why safe-or-risky is built entirely by application code from
    the same already-validated state the prompt was built from — nothing in it is
    ever read back from the model's response.

At every stage, what the application *deterministically enforces* is distinct from
what the *LLM is asked to interpret* — see
[Evidence & Safety Architecture](#evidence--safety-architecture).

---

## Example Investigation

The one scenario currently implemented ([`backend/app/spe/n_plus_one.py`](backend/app/spe/n_plus_one.py))
is an N+1 database query regression on a service called `candidate-search-service`.
The timeline is deterministic and seeded — the same seed always produces the same
data (see [`docs/ARCHITECTURE.md` §8](docs/ARCHITECTURE.md#8-simulated-production-environment-spe)):

| Offset | Event |
|---|---|
| T0 | Baseline traffic, nothing unusual |
| T0 + 30 min | Deployment: candidate ranking now fetches per-candidate skill match details |
| T1 + 2 min | p99 latency begins climbing |
| T1 + 5 min | DB connection pool utilization begins climbing |
| T1 + 10 min | Connection pool exhausted; timeouts/errors spike |

Nothing generated by the scenario — not the deployment description, not a log
message, not an error type — contains the words "N+1," "root cause," or "bug"; this
is enforced by a test
(`test_spe_logs_correlation.py::test_evidence_supports_n_plus_one_hypothesis_without_stating_it`).
The causal story has to be *reconstructed* from correlated, staggered evidence, the
same way a real on-call engineer would:

- **Investigation:** the Deployment agent finds the ranking-change deployment; the
  Metrics agent finds `db_query_count`, `db_connection_utilization_pct`,
  `latency_p99_ms`, and `error_rate` all degrading, each starting at a different,
  staggered offset; the Logs agent finds `WARN`/`ERROR` entries escalating over time.
- **RCA:** multiple competing hypotheses are generated from these findings (which
  specific text they contain is not hard-coded anywhere in the codebase — it's
  derived by the model from whatever evidence it was actually shown; see
  `test_rca_agent.py` and `test_action_planner.py::test_recommendation_is_derived_from_evidence_not_hard_coded`
  for the tests that specifically guard against hard-coding).
- **Verification:** the leading hypothesis is independently re-tested — the
  Verification agent re-queries deployments and all four relevant metrics fresh,
  computes whether query volume amplified by ≥2× and whether connection utilization
  reached ≥90% after the deployment (plain Python, not the LLM — see
  [`backend/app/agents/verification.py`](backend/app/agents/verification.py)), and
  only then asks the LLM to weigh the result.
- **Action:** if confirmed, the Action Planner recommends one concrete remediation
  action with a risk level, expected impact, and rollback plan for *that action* —
  derived from the confirmed hypothesis, not templated.
- **Approval:** a real, persisted decision is recorded against that specific action —
  the recommended action is never executed automatically regardless of the decision;
  see [Safety / Design Principles](#safety--design-principles).
- **Report:** a real, persisted `IncidentReport` narrative is generated, grounded in
  exactly the facts above — nothing invented, nothing re-derived by the model.

This exact scenario has been run against real Gemini, not just `MockProvider` — see
[Resume-Relevant Metrics](#resume-relevant-metrics) for the measured result. You can
run it yourself and inspect real output — see [Getting Started](#getting-started).

---

## Agent Architecture

| Agent | Type | Input | Output | Tools | Persistence |
|---|---|---|---|---|---|
| **Triage** | LLM | Raw incident trigger (dict) | `TriageResult` — severity, affected service, investigation plan, confidence (no root-cause field) | — | `AgentExecution` + `ToolCall` per call |
| **Logs Investigation** | LLM + tools | `TriageResult` (or none) | `Finding` (source="logs") | `query_logs` | `AgentExecution`, `Evidence` per retrieved log, `Finding` + citation links |
| **Metrics Investigation** | LLM + tools | `TriageResult` (or none) | `Finding` (source="metrics") | `query_metrics` (×5 metric series) | Same, plus always exactly 5 `Evidence` rows (one per known metric, even if empty) |
| **Deployment Investigation** | LLM + tools | `TriageResult` (or none) | `Finding` (source="deployment") | `query_deployments` | Same |
| **Root Cause Analysis** | LLM | Persisted `Finding[]`/`Evidence` (via repositories — never the SPE) | Multiple competing `RCAHypothesis[]` with confidence + evidence links | — | `AgentExecution`, one `Hypothesis` row per hypothesis + evidence links |
| **Verification** | LLM + tools | Highest-confidence viable `RCAHypothesis` | `VerificationResult` (CONFIRMED / REJECTED / INCONCLUSIVE + confidence + observations) | `query_deployments`, `query_metrics` (fresh re-query, 6 fixed observations) | `AgentExecution`, `Evidence` per observation, `VerificationResult` (when a hypothesis was actually verified) |
| **Action Planner** | LLM + deterministic safety rules | Confirmed `RCAHypothesis` + `VerificationResult` | `RecommendedActionResult` — action, rationale, risk, expected impact, rollback plan, `requires_human_approval`, confidence | — | `AgentExecution`, one `RecommendedAction` row |
| **Human Approval** | Deterministic — zero LLM calls | `RecommendedActionResult` + an explicit `ApprovalDecisionRequest` (or none) | `ApprovalResult` — decision, timestamp, rejection reason (or `pending`) | — | One `Approval` row (only once a real decision is supplied; immutable thereafter) |
| **Final Report** | LLM (narrative only) + deterministic structured record | Every upstream typed result (triage/findings/hypotheses/verification/action/approval) | `IncidentReportResult` — narrative + `structured_summary` (JSONB, answers all ten project-brief questions) | — | `AgentExecution`, one `IncidentReport` row |

Every agent module lives in its own file under
[`backend/app/agents/`](backend/app/agents/) and depends only on `LLMProvider` (an
abstract protocol, never a concrete SDK) and repositories — never a raw SQLAlchemy
session, never another agent module directly, never `app.graph` itself (the graph
node wraps each agent, not the other way around). Human Approval is the one exception —
it lives in [`backend/app/services/`](backend/app/services/), not `app/agents/`,
specifically because it makes zero LLM calls; that distinction is encoded in the
codebase layout, not just in prose. The Action Planner being LLM-backed and the Final
Report's narrative/structured-record split are both deliberate, documented decisions —
see [Engineering Decisions](#engineering-decisions).

---

## Evidence & Safety Architecture

Every real agent follows the same anti-hallucination pipeline:

```
Agent → typed tool → actual observation → persisted Evidence → controlled evidence label
      → LLM interpretation → validated citation → Finding / Hypothesis / VerificationResult
```

Concretely:

1. An agent calls a typed tool (`query_logs`, `query_metrics`, `query_deployments`)
   with a bounded, validated `limit` — the tool truncates and returns real data from
   the simulated production environment. The LLM never touches this layer.
2. Every item retrieved is persisted as its own `Evidence` row **before** the LLM is
   ever called — the evidence exists in the database independently of whether the
   model ever mentions it.
3. The agent assigns each evidence item a short label ("E1", "E2"... for
   investigation agents, "RE1"... for RCA, "V1".."V6" for verification) and keeps its
   own label→`Evidence.id` map. Only these labels — never raw database IDs — are ever
   shown to the model.
4. The model is asked to cite labels, not invent identifiers, when it wants to say a
   `Finding`/`Hypothesis`/`VerificationResult` is supported (or contradicted) by
   specific evidence.
5. After the response returns, **every cited label is checked against the agent's own
   map**. A label that doesn't exist in that map — because the model invented it, or
   cited something it was never shown — is silently dropped. It never becomes a
   database link, and it never raises an error; the response is simply treated as if
   that citation weren't there. This is verified directly by tests such as
   `test_no_fabricated_evidence_is_accepted_for_invalid_citations` and
   `test_hallucinated_citation_is_dropped_not_persisted`.

**Deterministic confidence guards** (application code, not the LLM):
- A hypothesis or verification verdict with **zero validated supporting citations**
  has its confidence forcibly clamped to `0.2`, regardless of what the model itself
  claimed — a hallucinated citation and a genuinely absent one are treated
  identically.
- RCA's authoritative `overall_confidence` is the `max()` of its own *persisted*
  hypotheses' confidences — never the model's separately self-reported
  "overall confidence" field, which is recorded for inspection but never trusted.
- A recommended action's confidence can never exceed the verification confidence it
  rests on (`min(model_confidence, verification_confidence)`).
- Whether an action `requires_human_approval` is derived purely from its risk level
  by application code — the model is never even asked for that field.
- The Final Report's persisted `structured_summary` — the queryable, audited half of
  the report — is built entirely by application code from already-validated state.
  The LLM is asked for exactly one field, narrative prose, and nothing it writes is
  ever read back into the structured record; a wildly different narrative is proven
  (by test) not to change one byte of it.

**Why the LLM never controls authoritative evidence:** every one of the guards above
exists because raw LLM output is never trusted as application state (see
`CLAUDE.md` §5). The model interprets; the application decides what's true, what's
linked, and what's safe.

**The human approval boundary:** regardless of confidence, regardless of risk level,
no recommended action is ever executed by this system. There is no rollback tool,
deployment API, or shell-execution capability anywhere in the codebase. A recommended
action now does carry a real, persisted `Approval` decision (Milestone 12) — but
"approved" and "executed" remain structurally distinct concepts; approving an action
only ever records that a human decided to approve it, and there is no code path from
an `Approval` row to any execution.

---

## Persistence Model

PostgreSQL is the single source of truth (Redis is provisioned in Docker Compose but
not yet used by any code path — see [Technology Stack](#technology-stack)). 14 tables,
defined in [`backend/app/db/models.py`](backend/app/db/models.py) and created by four
Alembic migrations (one initial schema + three small additive migrations — see
[Engineering Decisions](#engineering-decisions)), cover the full investigation
lifecycle:

| Table | Purpose |
|---|---|
| `incidents` | The incident being investigated (title, raw trigger, status) |
| `agent_executions` | One row per real agent invocation (which agent, status, timing) |
| `tool_calls` | Every bounded external call an agent makes — SPE queries **and** LLM calls (`tool_name="llm.generate_structured"`), reusing one boundary for both |
| `evidence` | Every raw observation retrieved from the SPE, linked to the `tool_call` that fetched it |
| `findings` | One structured finding per investigation agent per run, linked to its evidence citations |
| `finding_evidence_links` | Join table: which evidence backs which finding |
| `hypotheses` | RCA's competing root-cause hypotheses, each with a confidence score |
| `hypothesis_evidence_links` | Join table: which evidence supports/contradicts which hypothesis |
| `verification_results` | The outcome of independently re-testing a hypothesis |
| `verification_result_evidence_links` | Join table: which evidence backed a verification outcome |
| `recommended_actions` | Risk-tagged remediation recommendations (action, rationale, risk, expected impact, rollback plan, approval requirement, confidence) |
| `approvals` | Human approval/rejection records for a recommended action, with an optional rejection reason. No DB-level uniqueness on `action_id` — one-decision-per-action immutability is enforced in application code (`app.services.approval_service`), a deliberate choice for this single-operator local demo |
| `incident_reports` | Final narrative report per incident, plus a JSONB `structured_summary` answering all ten project-brief questions traceably by id — one row per incident (unique FK) |
| `runbook_chunks` | pgvector-backed table prepared for future runbook-retrieval (RAG); the `vector` extension is enabled and round-trip-tested, but **no agent currently reads or writes it** — this is schema/infrastructure, not an active feature (Milestone 17) |

All primary keys are UUIDs, all foreign keys are `ON DELETE CASCADE`, and all
`confidence` columns carry a `0 <= x <= 1` check constraint. Access goes exclusively
through a repository layer (`backend/app/repositories/`) — one class per aggregate,
constructor-injected with a `Session`, never handed an ORM object to the graph
directly.

---

## Technology Stack

**Backend**
- Python 3.11
- FastAPI (currently exposes only `GET /health` — see [Limitations](#limitations))
- Pydantic v2 (structured validation at every agent boundary)
- SQLAlchemy 2.0 (typed ORM)
- Alembic (migrations)

**AI / Orchestration**
- LangGraph (agent graph orchestration, checkpointing)
- Google Gemini via `google-genai`, behind a provider abstraction (`LLMProvider`)
- A deterministic, network-free `MockProvider` used by default and by the entire
  automated test suite

**Database**
- PostgreSQL 16 (`pgvector/pgvector:pg16` image — pgvector extension enabled and
  tested, not yet used by an active feature)

**Infrastructure**
- Docker Compose (Postgres, backend, frontend skeleton — see
  [Limitations](#limitations) for what's actually wired up)

**Testing**
- pytest, against a real Postgres container (no database mocking) and the real
  in-process Simulated Production Environment (no SPE mocking)

Redis and the Next.js frontend exist in `docker-compose.yml` but are not
meaningfully used by the current backend implementation — checkpointing is
LangGraph's in-memory `InMemorySaver`, not Redis, and the frontend is a one-page
placeholder. They are not listed above as "used" technologies for that reason; see
[Limitations](#limitations).

---

## Project Structure

```
ai-incident-commander/
├── backend/
│   ├── app/
│   │   ├── agents/          # One real agent module per LLM-backed stage
│   │   │   ├── triage.py
│   │   │   ├── logs_investigation.py
│   │   │   ├── metrics_investigation.py
│   │   │   ├── deployment_investigation.py
│   │   │   ├── rca.py
│   │   │   ├── verification.py
│   │   │   ├── action_planner.py
│   │   │   └── report.py
│   │   ├── services/         # Deterministic, zero-LLM-call services
│   │   │   └── approval_service.py
│   │   ├── graph/            # LangGraph state, node wiring, checkpointing
│   │   │   ├── state.py
│   │   │   ├── nodes.py
│   │   │   └── graph.py
│   │   ├── tools/            # Typed, bounded wrappers over the SPE
│   │   │   └── spe_tools.py
│   │   ├── spe/               # Simulated Production Environment
│   │   │   └── n_plus_one.py
│   │   ├── llm/               # Provider abstraction (Gemini + Mock)
│   │   ├── db/                 # SQLAlchemy models
│   │   ├── repositories/       # Data-access layer (one class per aggregate)
│   │   └── main.py             # FastAPI app (GET /health only)
│   ├── alembic/versions/       # Four migrations: initial schema + 3 small additive ones
│   └── tests/                  # 231 tests — see Testing
├── frontend/                   # Next.js skeleton (Milestone 1 only, no functionality)
├── docker-compose.yml
├── .env.example
├── CLAUDE.md                   # Permanent engineering rules for this project
└── docs/
    ├── ARCHITECTURE.md         # Full system design, current vs. target
    ├── ROADMAP.md              # Milestone-by-milestone plan and status
    ├── DECISIONS.md            # ADRs — every non-obvious design decision
    ├── DEVELOPMENT.md          # Setup, run, test, troubleshooting
    └── SESSION_LOG.md          # Chronological build log
```

---

## Getting Started

Verified on Windows with PowerShell; see
[`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) for the complete, actively-maintained
version of these instructions (Command Prompt / Git Bash activation, troubleshooting
for port conflicts, etc.).

### Prerequisites

- Python 3.11+
- Docker Desktop
- Git

### 1. Clone and create an isolated virtual environment

```powershell
git clone <this-repo-url>
cd ai-incident-commander
python -m venv .venv
.venv\Scripts\Activate.ps1
```

### 2. Install dependencies

```powershell
python -m pip install --upgrade pip
pip install -r backend\requirements-dev.txt
```

### 3. Configure environment

```powershell
Copy-Item .env.example .env
```

The defaults require no changes to run entirely in mock mode (no API key, no
network calls). See [Environment Variables](#environment-variables) for what each
setting does.

### 4. Start Postgres

```powershell
docker compose up -d postgres
```

If port 5432 is already in use on your machine (common with a native Postgres
install), change `POSTGRES_PORT` in `.env` and export the same value in your shell —
see the Troubleshooting section of
[`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md#running-everything-with-docker-compose).

### 5. Apply database migrations

```powershell
cd backend
alembic upgrade head
```

### 6. Run the test suite

```powershell
pytest -v
```

Expect **230 passed, 1 skipped** (the skipped test is a live-Gemini smoke test that
requires a real API key — see [Testing](#testing)).

### 7. Run the backend

```powershell
uvicorn app.main:app --reload
```

```powershell
curl http://localhost:8000/health   # {"status":"ok"}
```

### 8. Run the simulated incident scenario directly

```powershell
python -m app.spe
```

Prints the deployment record, sample log lines from each phase of the timeline, and
baseline-vs-degraded metric values for the N+1 scenario.

### 9. Run a full agent investigation manually

```powershell
python -c "from app.db.session import SessionLocal; from app.repositories.incident_repository import IncidentRepository; from app.graph import run_incident_workflow, IncidentState; from app.db.models import ApprovalDecision; from app.services.approval_service import ApprovalDecisionRequest; s = SessionLocal(); i = IncidentRepository(s).create(title='manual test', raw_trigger={'service': 'candidate-search-service'}); s.commit(); state = IncidentState(incident_id=i.id, raw_trigger={'service': 'candidate-search-service'}, approval_decision_request=ApprovalDecisionRequest(decision=ApprovalDecision.APPROVED)); r = run_incident_workflow(state); print(r.status, r.approval_status); print(r.final_report.narrative)"
```

This runs the real, complete 12-node graph — Triage through Final Report, including a
real persisted human approval decision — against `MockProvider` by default, all
persisted to Postgres. To run it against real Gemini instead, see
[`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md#real-gemini-end-to-end-run-full-12-node-graph).

---

## Environment Variables

All variables are documented with placeholder values in
[`.env.example`](.env.example). **Never commit `.env`** — it is gitignored.

| Variable | Required? | Default | Notes |
|---|---|---|---|
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Optional | `incident_commander` / `change_me` / `incident_commander` | Used by the Docker Compose Postgres container |
| `POSTGRES_HOST` / `POSTGRES_PORT` | Optional | `localhost` / `5432` | Host-side connection for local (non-Docker) `alembic`/`pytest`; the backend **container** always targets `postgres:5432` internally regardless of this value — see `docs/DECISIONS.md` ADR-017 |
| `REDIS_HOST` / `REDIS_PORT` | Optional | `redis` / `6379` | Provisioned in Compose; not currently read by any backend code path |
| `LLM_PROVIDER` | Optional | `mock` | `"mock"` or `"gemini"` — see below |
| `GEMINI_API_KEY` | Only if `LLM_PROVIDER=gemini` | *(blank)* | Free-tier key from https://aistudio.google.com/ |
| `GEMINI_MODEL` | Optional | `gemini-2.0-flash` | Only read when `LLM_PROVIDER=gemini`. **The tracked default is stale** — Google returns `404` for it as of this writing. `gemini-2.5-flash` is confirmed working (used for the real end-to-end run in [Resume-Relevant Metrics](#resume-relevant-metrics)); override with `$env:GEMINI_MODEL` until a future update changes the tracked default deliberately |
| `BACKEND_PORT` / `FRONTEND_PORT` | Optional | `8000` / `3000` | Docker Compose host port mappings |
| `NEXT_PUBLIC_API_BASE_URL` | Optional | `http://localhost:8000` | Frontend skeleton only, no functional effect yet |

**`MockProvider` (default):** requires no key and makes no network calls. Both text
and structured output are derived deterministically from a hash of the prompt — the
same input always produces the same output, which is what makes the entire
automated test suite reproducible without a live LLM.

**Enabling Gemini:** set `LLM_PROVIDER=gemini` and `GEMINI_API_KEY=<your key>` in
`.env`. `get_llm_provider()` then returns a `GeminiProvider` making real, metered
(free-tier) API calls — no other code changes anywhere in the system.

---

## Testing

**231 automated tests** (230 passed, 1 skipped) as of the last full suite run,
against a real Postgres container and the real in-process SPE — nothing is mocked
except the LLM boundary (`MockProvider`), and even that only by explicit design
(see [Safety / Design Principles](#safety--design-principles)).

| Category | Examples | Count |
|---|---|---|
| Agent / service unit tests | Verification (27), Approval Service (17), RCA (16), Action Planner (15), Report (11), Logs/Metrics/Deployment Investigation (9+7+9), Triage (7) | 118 |
| Graph orchestration tests | Node construction/ordering, disagreement loop, failure handling, checkpointing, per-stage integration (triage/investigation/rca/verification/action-planning/human-approval/report) | 41 |
| SPE / tool tests | Scenario generation, determinism, metric/log correlation, typed tool validation | 36 |
| LLM provider tests | Mock provider behavior, provider selection, Gemini request/response normalization (against monkeypatched fakes, no real network call) | 23 |
| Persistence / repository tests | Incident CRUD, cross-entity lifecycle chains, migrations, pgvector round-trip | 11 |
| Health check | `GET /health` | 1 |
| Live-Gemini integration | Exactly 1 test, marked `@pytest.mark.integration`, auto-skips without a real `GEMINI_API_KEY` | 1 |
| **Total** | | **231** |

Failure-path coverage is explicit and deliberate at every real agent: provider
failure, malformed structured response, tool failure, missing/invalid input, and
persistence failure are each their own test, not an afterthought. The Human Approval
service and Final Report agent each have dedicated tests proving idempotency
(duplicate/conflicting decisions never create a second row or overwrite the first)
and grounding (a wildly different LLM narrative is proven not to change the persisted
structured record at all), respectively.

**Gemini integration tests are explicitly separated from the default suite.** Only
one automated test (`test_triage_agent_gemini_integration.py`) makes a real Gemini
call, is marked `@pytest.mark.integration`, and skips automatically without a key —
every other agent shares the exact same `LLMProvider.generate_structured` code path,
so a redundant per-agent live `pytest` test wasn't added (see
[`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) Known Issues for the full reasoning). No
default `pytest` run requires network access or a real API key. Separately, the full
12-node graph *has* been run once against real Gemini as a manual check (not a
`pytest` test) — see [Resume-Relevant Metrics](#resume-relevant-metrics) and
[`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md#real-gemini-end-to-end-run-full-12-node-graph)
for the exact reproduction steps and measured result.

---

## Safety / Design Principles

- **Evidence before conclusions.** No agent returns a bare assertion — every finding,
  hypothesis, and verdict carries its evidence, its confidence, and its reasoning.
- **Agents reason; tools retrieve.** No LLM call ever touches the simulated
  production environment directly — only typed, bounded tool functions do.
- **Deterministic checks remain application-owned.** Threshold comparisons,
  before/after relationships, and confidence derivation are computed in plain
  Python, never asked of the model.
- **LLM confidence is never blindly trusted.** Every self-reported confidence value
  is either re-derived deterministically or clamped when its supporting citations
  don't validate.
- **Failed verification cannot become successful verification.** A REJECTED or
  INCONCLUSIVE verification result structurally cannot produce a confident
  remediation recommendation — the LLM isn't even called on that path.
- **No automatic production actions.** There is no execution capability anywhere in
  this codebase — recommending a remediation and executing one are, on purpose,
  two entirely different (and currently one entirely unbuilt) things.
- **High-risk actions require human approval.** `requires_human_approval` is
  computed from risk level by application code, not requested from the model, and a
  decision is never auto-approved — no decision supplied means the action stays
  PENDING.
- **Approval decisions are immutable.** Once a real APPROVED/REJECTED decision is
  persisted for an action, every later call returns that same decision — never a
  second, contradictory row, and never a silent overwrite.
- **An LLM narrative can never corrupt the audited record.** The Final Report's
  entire persisted structured summary is built by application code from
  already-validated state; the model's only output is prose that is never read back
  into that record.
- **Investigation loops are bounded.** The disagreement/re-investigation loop has a
  hard, configurable iteration cap — it is provably impossible for it to run forever.
- **Every important step is auditable.** Every agent call, tool call, and structured
  output is a persisted, joinable Postgres row.

---

## Engineering Decisions

Full detail and alternatives considered live in
[`docs/DECISIONS.md`](docs/DECISIONS.md) (28 ADRs). The most load-bearing ones:

- **Provider abstraction exists** so the system never depends on a specific LLM
  SDK — agents import `LLMProvider`, never `google-genai` (ADR-001).
- **The Simulated Production Environment is separate from incident persistence** —
  it's pure in-memory generation from a seeded RNG, sharing no code path with
  `app/db/`, so it's trivially resettable and can never leak into the audit trail
  as if it were real infrastructure (ADR-018).
- **Evidence labels are validated, never trusted UUIDs** — every agent that cites
  evidence does so through agent-controlled labels checked against a real
  label→database-ID map; a label the model invents is silently dropped rather than
  becoming a phantom link (ADR-022).
- **RCA confidence is derived deterministically** — the authoritative confidence
  used for routing is `max()` of the persisted, already-validated hypothesis
  confidences, never the model's own separately self-reported number (ADR-024).
- **Verification has deterministic checks before LLM interpretation** — objective
  before/after relationships (amplification factor, saturation) are computed in
  plain Python and only then shown to the model; the 3-state
  CONFIRMED/REJECTED/INCONCLUSIVE status and its evidence-relationship split live at
  the application layer since the original schema had no room for a third state
  (ADR-025).
- **Action planning has safety guards, not model trust** — the LLM is only called at
  all when verification confirmed a hypothesis; approval requirement and the
  confidence ceiling are both computed by application code (ADR-026). This is also
  a documented, explicit exception to this project's default of "the Action Planner
  is deterministic, not an LLM agent" (`CLAUDE.md` §4) — recorded rather than
  applied silently.
- **Approval is treated as a hard human boundary**, not a formality — no code path
  anywhere in the system transitions a recommended action to "executed" (ADR-007).
- **Human Approval is a deterministic service, not an agent** — it lives in
  `app/services/`, not `app/agents/`, specifically to keep "zero LLM calls" visible in
  the codebase layout, not just in prose; idempotency (one immutable decision per
  action) is enforced in application code rather than a new database constraint
  (ADR-027).
- **Final Report's narrative can never corrupt the audited record** — the model is
  asked for exactly one field, prose; the entire persisted structured summary is built
  by application code from the same already-validated state, the same
  "deterministic-code-over-LLM-reasoning" pattern ADR-024 applied to RCA confidence,
  taken to its limit (ADR-028).

---

## Limitations

Honest, current limitations as of the last completed milestone:

- **Simulated production environment, not real integrations.** The system
  investigates a synthetic, in-memory scenario generator — it has never connected to
  a real logging/metrics/deployment system.
- **No automatic remediation.** There is no rollback tool, deployment API, or
  shell-execution capability anywhere in the codebase. Recommending an action and
  executing one are structurally distinct, and only the former exists.
- **No DB-level uniqueness constraint on approvals.** One-decision-per-action
  immutability is enforced only in `app.services.approval_service`, a deliberate
  choice for this single-operator local demo (ADR-027) — revisit if the system ever
  gains concurrent/multi-actor approval access.
- **The tracked `GEMINI_MODEL` default is stale.** `.env.example`/`app/config.py`
  still default to `gemini-2.0-flash`, which the real API now rejects with `404`;
  `gemini-2.5-flash` is confirmed working (see
  [Resume-Relevant Metrics](#resume-relevant-metrics)) but the tracked default itself
  hasn't been changed.
- **No HTTP API to trigger an investigation.** The backend exposes only
  `GET /health`; every example above runs the graph directly from Python. A REST/
  WebSocket surface is a separate, not-yet-started milestone.
- **No functional frontend.** The Next.js app is a one-page placeholder from
  Milestone 1; there is no incident dashboard or agent trace viewer yet.
- **Single-user, local demo — no authentication.** There is no login, session, or
  multi-user concept anywhere in the system, by design (ADR-012).
- **Only one incident scenario exists.** The N+1 query regression is the only
  implemented `ScenarioEnvironment`; the Protocol is designed to support more, but
  no others have been built yet.
- **pgvector is enabled but unused.** The extension is installed and round-trip
  tested; no agent currently performs retrieval against `runbook_chunks`.
- **Only one agent has an automated live-Gemini test.** `test_triage_agent_gemini_integration.py`
  is the only `pytest` test that makes a real API call (skipped by default, no key
  configured in CI/most environments). Every real agent *has* been exercised against
  real Gemini at least once, though — via the manual, non-automated full-graph run
  documented in [Resume-Relevant Metrics](#resume-relevant-metrics) — but that's a
  one-off manual verification, not a repeatable, automated regression test the way
  Triage's is.
- **Redis is provisioned but not used.** LangGraph checkpointing is in-memory
  (`InMemorySaver`), process-local, and does not survive a restart.

---

## Roadmap

The MVP (Phase 0 + Phase 1, Milestones 0–13) is complete. Realistic near-term work
that is **not yet implemented** (see [`docs/ROADMAP.md`](docs/ROADMAP.md) for full
detail on each, all Phase 2+):

- **Additional incident scenarios** — memory leak, external API slowdown, bad
  config, and slow-query regressions, implementing the same `ScenarioEnvironment`
  Protocol as the N+1 scenario.
- **A FastAPI REST + WebSocket surface** — so an investigation can be triggered and
  observed without writing Python directly.
- **A functional Next.js frontend** — an incident dashboard and agent trace viewer
  built against the above API.
- **pgvector-backed runbook retrieval (RAG)** — actually reading from
  `runbook_chunks` during investigation/RCA, not just having the table exist.
- **Application observability** — OpenTelemetry/Prometheus/Loki/Grafana for the
  Incident Commander backend itself (separate from the simulated incidents it
  investigates).
- **CI** — automated lint/type-check/test-suite runs on every change.

---

## Resume-Relevant Metrics

Metrics actually measured in this repository — the mocked test suite, and one real,
metered Gemini end-to-end run against the N+1 scenario:

| Metric | Value |
|---|---|
| Total graph nodes, all real (no stubs remaining) | 12 of 12 |
| Real LLM-backed agent stages | 7 (Triage, Logs/Metrics/Deployment Investigation, RCA, Verification, Action Planner) + Final Report (narrative only) = 8 |
| Real deterministic (zero-LLM-call) stages | Human Approval, plus the disagreement/confidence gate |
| Parallel investigation branches | 3 |
| Automated tests | 231 (230 passed, 1 skipped, 0 failed) |
| Persisted database entities (tables) | 14 |
| Architecture Decision Records | 28 |
| Alembic migrations | 4 |
| Fixed observations per verification pass | 6 (always exactly 6 — bounded by design) |
| Max evidence retrieved per investigation branch | 20 (logs), 30 × 5 metrics (metrics), 5 (deployments) |

**Real Gemini 2.5 Flash end-to-end run** (N+1 scenario, `run_incident_workflow` against
`get_llm_provider()` with `LLM_PROVIDER=gemini`, not `MockProvider` — full reproduction
steps in
[`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md#real-gemini-end-to-end-run-full-12-node-graph)):

| Metric | Measured value |
|---|---|
| Workflow status | `COMPLETE` |
| `AgentExecution`s | 8 / 8 `SUCCEEDED` |
| `ToolCall`s | 16 |
| `Evidence` rows | 32 |
| Hypotheses generated | 3 |
| Verification result | `CONFIRMED`, confidence 1.0 |
| Recommended action | Roll back the deployment (risk `LOW`, `requires_human_approval=True`) |
| Human approval decision | `APPROVED` |
| End-to-end latency | 84.17s |
| Gemini tokens (prompt / completion / total) | 20,238 / 3,013 / 30,800 |

These are the first complete, correctly-instrumented token totals this project has
produced. An earlier real Gemini run (before a since-fixed instrumentation gap in the
three investigation agents — see `docs/DEVELOPMENT.md` Known Issues) reported lower
totals (15,880 / 2,143 / 23,742); those numbers are **documented as an undercount, not
corrected** — 3 of that run's 7 real Gemini calls had no persisted token usage at the
time. Both runs' incident data were deleted after inspection; the repository carries
zero residual rows from either.

---

## License

No license has been specified for this repository yet.

---

## Documentation

For anyone evaluating this project in more depth:

- [`CLAUDE.md`](CLAUDE.md) — the permanent engineering rules this project was built
  under (cost constraints, agent roster, core principles)
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — full system design, explicitly
  marked current-vs-target
- [`docs/ROADMAP.md`](docs/ROADMAP.md) — milestone-by-milestone plan and status
- [`docs/DECISIONS.md`](docs/DECISIONS.md) — every non-obvious design decision, with
  alternatives considered
- [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) — the authoritative, actively
  maintained setup/run/test/troubleshooting guide
- [`docs/SESSION_LOG.md`](docs/SESSION_LOG.md) — chronological build log, one entry
  per development session
