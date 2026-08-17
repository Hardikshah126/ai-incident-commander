# ARCHITECTURE.md — AI Incident Commander

**Status: partially implemented.** §5 (persistence model, Milestone 2), §8 (Simulated
Production Environment, Milestone 3), and §6 (LLM provider abstraction, Milestone 4)
are implemented — see `docs/ROADMAP.md` for what's built vs. still target-only. §3–4
(agent graph) remain the *target* architecture that later milestones must converge on.
Update this file only when the actual architecture changes, per the Session End
Protocol in `CLAUDE.md`.

---

## 1. System overview

AI Incident Commander has three logical parts that must not be confused with each
other, because two of them both involve "logs/metrics/observability":

1. **The Simulated Production Environment (SPE)** — a scenario generator that produces
   correlated logs, metrics, deployment events, and (optionally) traces for a fake
   incident (e.g. an N+1 query, a memory leak). This is the *data the agents
   investigate*. It is not real infrastructure and does not run real workloads.
   Implemented at Milestone 3 — see §8.
2. **The Incident Commander application** — the FastAPI backend, LangGraph agent
   orchestration, Postgres/Redis persistence, and Next.js frontend that investigates
   incidents produced by the SPE.
3. **The application's own observability stack** — OpenTelemetry + Prometheus + Loki +
   Grafana, used to monitor the Incident Commander application *itself* (e.g. how long
   an agent run took, error rates). This is standard ops tooling for the demo, separate
   from the SPE.

```
                 ┌─────────────────────────────┐
                 │  Simulated Production Env.   │
                 │  (scenario generator)        │
                 │  logs / metrics / deploys    │
                 └───────────────┬───────────────┘
                                 │ investigated via internal tool-call API
                                 ▼
┌───────────────────────────────────────────────────────────────────┐
│                      Incident Commander backend                    │
│                                                                     │
│   FastAPI  ──▶  LangGraph orchestrator  ──▶  Postgres (source of   │
│   (REST +        (agents, §3)               truth) + pgvector      │
│   WebSocket)                            ──▶  Redis (transient/     │
│                                               pubsub/cache)         │
└───────────────────────────────────────────────────────────────────┘
                                 │ WebSocket (via Redis pub/sub)
                                 ▼
                    ┌─────────────────────────┐
                    │   Next.js frontend       │
                    │   incident dashboard,    │
                    │   agent trace viewer     │
                    └─────────────────────────┘

  (separately) OpenTelemetry → Prometheus / Loki → Grafana
  monitors the backend/frontend above — not the SPE.
```

---

## 2. Data flow (end to end)

1. A client (frontend, script, or test) triggers an incident: `POST /incidents` with a
   scenario selection or a raw alert payload. Backend creates an `Incident` row
   (Postgres) with status `NEW`.
2. The orchestrator starts a LangGraph run for that incident. A unique
   `agent_execution_id` is generated per node execution and persisted.
3. Investigation agents call into the SPE's internal tool API (log query, metrics
   query, deployment query — deterministic Python functions/tools, not another LLM) to
   pull raw data relevant to the incident's time window and affected service.
4. Raw tool results are persisted as `Evidence` rows, linked to the `AgentExecution`
   that produced them.
5. Each agent turns evidence into one or more structured `Finding` objects (Pydantic,
   validated) — never raw prose. Findings are persisted.
6. The Root Cause Analysis Agent consumes findings across all investigation agents and
   proposes one or more `Hypothesis` records, each with supporting/contradicting
   evidence references and a confidence score.
7. A **deterministic** disagreement/confidence gate (not an LLM) evaluates the
   hypothesis set:
   - If hypotheses conflict, or confidence is below threshold, or evidence coverage is
     incomplete, the orchestrator routes back to investigation agents with a targeted
     follow-up request (bounded retry count).
   - Otherwise, the strongest hypothesis proceeds to verification.
8. The Verification Agent attempts to confirm or refute the leading hypothesis against
   additional/held-back evidence, producing a `VerificationResult`.
9. The **Action Planner** (deterministic service, not an LLM) maps the verified root
   cause to one or more candidate remediation actions, tagged with a risk level, using
   a rule table — not free-form generation.
10. Any action above a `SAFE` risk threshold requires a human `Approval` record before
    it can be marked "executed" (simulated execution only in this project).
11. An `IncidentReport` is generated (LLM-assisted natural-language summary layered over
    the fully structured, already-persisted evidence/hypothesis/verification chain) and
    persisted as the final auditable artifact.
12. State changes at each step are published to a Redis pub/sub channel keyed by
    incident ID; the FastAPI WebSocket endpoint relays them to connected frontend
    clients for live progress updates.

Every one of steps 2–11 is independently replayable from Postgres state alone — the
Redis layer can be wiped without losing the audit trail.

---

## 3. Agent graph (LangGraph)

```
        ┌────────────────┐
        │ Incident Triage │
        └────────┬────────┘
                 │ IncidentContext
                 ▼
   ┌─────────────┬─────────────────┬──────────────────┐
   ▼             ▼                 ▼                   
┌───────┐   ┌──────────┐   ┌──────────────┐
│ Logs  │   │ Metrics  │   │ Deployment   │   (parallel investigation)
└───┬───┘   └────┬─────┘   └──────┬───────┘
    └─────────────┼────────────────┘
                 ▼
      ┌────────────────────────┐
      │ Evidence Aggregation    │  (deterministic)
      └────────────┬────────────┘
                 ▼
      ┌────────────────────────┐
      │ Root Cause Analysis     │
      └────────────┬────────────┘
                 ▼
      ┌────────────────────────┐        insufficient evidence /
      │ Disagreement /          │───────▶ disagreement: route back to
      │ Confidence Gate (det.)  │        investigation agents (bounded)
      └────────────┬────────────┘
                 │ strong hypothesis
                 ▼
      ┌────────────────────────┐
      │ Verification Agent      │
      └────────────┬────────────┘
                 ▼
      ┌────────────────────────┐
      │ Action Planner (det.)   │
      └────────────┬────────────┘
                 ▼
      ┌────────────────────────┐
      │ Human Approval Gate     │
      └────────────┬────────────┘
                 ▼
      ┌────────────────────────┐
      │ Incident Report Gen.    │
      └────────────────────────┘
```

State schema (LangGraph state object) carries: incident ID, incident context, evidence
collected so far, findings so far, hypotheses so far, retry/loop counters (to bound the
disagreement loop), and the current node's structured output. All of this is a Pydantic
model, not a free-form dict.

---

## 4. Agent responsibilities

| Agent | Type | Input | Output |
|---|---|---|---|
| Incident Triage | LLM | raw incident trigger | structured `IncidentContext` (service, suspected time window, severity) |
| Logs Investigation | LLM + tools | `IncidentContext` | `Finding[]` from log evidence |
| Metrics Investigation | LLM + tools | `IncidentContext` | `Finding[]` from metrics evidence |
| Deployment Investigation | LLM + tools | `IncidentContext` | `Finding[]` from deploy/change evidence |
| Root Cause Analysis | LLM | all `Finding[]` | `Hypothesis[]` with confidence + evidence links |
| Verification | LLM + tools | leading `Hypothesis` | `VerificationResult` (confirmed/refuted + reasoning) |
| Action Planner | deterministic | verified root cause | `RecommendedAction[]` with risk level |

RAG usage: investigation and root-cause agents may retrieve relevant runbook/knowledge
snippets from a pgvector-backed store (operational knowledge base) as additional context
— this is retrieval into the prompt, not a substitute for structured evidence.

---

## 5. Persistence model (Postgres — source of truth)

**Status: implemented at Milestone 2** (`backend/app/db/models.py`, migration
`backend/alembic/versions/227ab4ca473c_initial_schema.py`). 14 tables — the 11 below
plus 3 join tables that give the "evidence refs" relationships a concrete relational
shape (see `docs/DECISIONS.md` ADR-015). All PKs are UUIDs (Python-generated, not
DB-generated). All FKs are `ON DELETE CASCADE`. `confidence` columns have a
`0 <= x <= 1` check constraint.

- `incidents` — title, raw_trigger (JSONB), status, service, severity, detected_at,
  created_at, updated_at
- `agent_executions` — incident_id (FK), agent_name, status, started_at, finished_at,
  error_message, created_at
- `tool_calls` — agent_execution_id (FK), tool_name, input/output (JSONB), duration_ms
- `evidence` — tool_call_id (FK), source, raw_payload (JSONB), collected_at
- `findings` — agent_execution_id (FK), finding_text, evidence_source, confidence,
  reasoning_summary, created_at
- `finding_evidence_links` — join table: finding_id + evidence_id (composite PK)
- `hypotheses` — incident_id (FK), description, confidence, status, created_at
- `hypothesis_evidence_links` — join table: hypothesis_id + evidence_id (composite PK)
  + `relationship_type` (`SUPPORTING`/`CONTRADICTING`)
- `verification_results` — hypothesis_id (FK), outcome, reasoning, created_at
- `verification_result_evidence_links` — join table: verification_result_id +
  evidence_id (composite PK)
- `recommended_actions` — incident_id (FK), description, risk_level, rationale,
  created_at
- `approvals` — action_id (FK), approver, decision, decided_at
- `incident_reports` — incident_id (FK, unique — one report per incident), narrative,
  structured_summary (JSONB), generated_at
- `runbook_chunks` — content, embedding (`pgvector`, 384 dimensions — see
  `docs/DECISIONS.md` ADR-016), source, created_at

FK ownership follows the three investigation-lifecycle chains directly: incidents own
`agent_executions`, `hypotheses`, and `recommended_actions`; `findings` and
`tool_calls`/`evidence` hang off `agent_executions` (not directly off `incidents`);
`verification_results` hang off `hypotheses`; `approvals` hang off
`recommended_actions`.

Repository/DAO layer (`backend/app/repositories/`): one class per natural aggregate —
`IncidentRepository`, `AgentExecutionRepository` (+ tool_calls),
`EvidenceRepository`, `FindingRepository`, `HypothesisRepository` (+
verification_results), `ActionRepository` (+ approvals), `ReportRepository`,
`RunbookRepository`. Each takes a `Session` via its constructor — no FastAPI
dependency, so they're usable from plain scripts, tests, and (later) API route
handlers alike.

Redis usage (transient only, never sole source of truth):
- LangGraph short-term run state / checkpointing during an active run
- Pub/sub channel per incident for WebSocket fan-out
- Rate-limit / dedup cache for LLM calls

---

## 6. LLM provider abstraction

**Status: implemented at Milestone 4** (`backend/app/llm/`).

`LLMProvider` (`app/llm/base.py`) is a `Protocol` with exactly three members:
`model_name` (property), `generate_text(prompt, *, system_prompt=None) ->
LLMTextResponse`, and `generate_structured(prompt, schema: type[T], *,
system_prompt=None) -> LLMStructuredResponse[T]`. Agents (Milestone 6+) depend on this
Protocol and the two response types (`LLMTextResponse`, `LLMStructuredResponse[T]`,
both carrying a best-effort `LLMUsage`) only — never on a concrete provider's SDK
classes.

Two implementations:
- **`GeminiProvider`** (`gemini_provider.py`) — wraps the `google-genai` SDK. All SDK
  usage (the `genai.Client`, `google.genai.types`, `google.genai.errors`) is confined
  to this one file. Structured output uses Gemini's `response_schema`/
  `response_mime_type="application/json"` and re-validates the returned JSON against
  the requested Pydantic schema before returning it.
- **`MockProvider`** (`mock_provider.py`) — no API key, no network calls. Both text
  and structured output are derived deterministically from a hash of
  `(system_prompt, prompt)` — same input always produces the same output. Supports
  one-shot `next_response` / `next_data` / `next_error` overrides so tests can force a
  specific response or simulated failure on the next call, then automatically revert
  to deterministic behavior.

`get_llm_provider(settings)` (`factory.py`) selects between them via the
`LLM_PROVIDER` env var (`"mock"` | `"gemini"`), defaulting to `mock` — the entire
project runs and tests with zero Gemini configuration, per the ₹0 constraint (`CLAUDE.md`
§2). Switching to a second real provider later requires only a new adapter behind
`LLMProvider`, never touching agent code.

**Errors:** every provider raises one of 5 fixed types from `app/llm/errors.py`
(`LLMProviderUnavailableError`, `LLMAuthenticationError`, `LLMRateLimitError`,
`LLMMalformedResponseError`, `LLMProviderFailure`) — no provider-specific exception
ever escapes `app/llm/`. No retry/backoff is implemented at this layer; that is an
orchestration-layer concern for Milestone 5+ to build on top of this taxonomy (see
`docs/DECISIONS.md` ADR-019).

**Security:** `Settings.gemini_api_key` is a Pydantic `SecretStr` (masked in
repr/logs); `GeminiProvider` never stores the raw key as a retrievable attribute after
constructing its client.

---

## 7. Boundaries and non-goals

- No real production infrastructure is touched or represented as real; the SPE is
  explicitly synthetic.
- No agent executes a destructive action without a persisted human approval.
- No Kubernetes, Kafka, Terraform, or cloud deployment automation.
- Frontend is a demo/operational console, not a multi-tenant product — no
  multi-tenancy, billing, or org/user management is in scope unless explicitly added
  via a recorded decision.

---

## 8. Simulated Production Environment (SPE)

**Status: implemented at Milestone 3** (`backend/app/spe/`) — one scenario (N+1
database query regression). Pure in-memory generation, never persisted (ADR-018);
independent of every other part of this document — no LLM calls, no LangGraph, no
Postgres/Redis involvement.

### Contract (`app/spe/base.py`)

`ScenarioEnvironment` is a `Protocol` every scenario generator implements:
`query_logs(...)`, `query_metrics(...)`, `query_deployments(...)` (each with keyword
filters for `service`, a `start`/`end` time range, plus a type-specific filter —
`level`/`trace_id` for logs, `metric_name` for metrics), and `reset(seed=None)`. This
is the exact shape future investigation agents (Milestone 6+) will call as tools —
agents call this interface, never raw data structures directly. Later scenarios
(Milestone 14: memory leak, external API slowdown, bad config, slow query) implement
the same Protocol.

### Scenario 1: N+1 database query regression (`app/spe/n_plus_one.py`)

Service: `candidate-search-service`. Deterministic and seedable — a single seeded
`random.Random` instance drives every random choice, consumed in a fixed order
(deployment → metrics → logs), so `NPlusOneScenario(seed=S)` always produces identical
data for a given `S`.

Timeline (offsets from `start_time`, all configurable via constants in
`n_plus_one.py`):

| Point | Offset | What happens |
|---|---|---|
| T0 | `start_time` | Baseline traffic — nothing unusual |
| T1 | T0 + 30 min | Deployment: candidate search ranking now fetches per-candidate skill match details |
| T2 | T1 + 2 min | p99 latency begins climbing |
| T3 | T1 + 5 min | DB connection pool utilization begins climbing |
| T4 | T1 + 10 min | Connection pool exhausted; timeouts/errors spike |
| end | T0 + 60 min | Degraded state persists through the end of the window (no auto-recovery — that's a later milestone's concern) |

Five metrics (`MetricName`) are emitted every minute across the full window:
`request_count`, `error_rate`, `latency_p99_ms`, `db_connection_utilization_pct`,
`db_query_count`. Each ramps from a baseline value to a degraded-plateau value over a
different window, staged to match the causal order above (query-count ramp starts at
T1, right after deploy; latency ramp starts at T2; DB-utilization ramp starts at T3;
error-rate spikes at T4) — an investigating agent has to notice this staggering to
reconstruct the causal chain, not just that "everything got worse."

Logs are emitted roughly every 8–22 seconds (jittered, one entry per simulated
request). Before T3 they're all `INFO` with query-count/duration metadata already
climbing (the earliest, quietest evidence). `WARN` ("connection pool utilization
high") starts appearing with increasing probability between T3 and T4. `ERROR`
(`QueryTimeoutError` / `ConnectionPoolExhaustedError`) dominates after T4.

The single `DeploymentEvent` (at T1) describes a plausible feature change — "per-candidate
skill match scoring... fetches detailed skill breakdown for each candidate" — and
never states a diagnosis. Nothing generated anywhere (deployment record, log messages,
error types) contains the literal terms "N+1," "root cause," or "bug" —
`backend/tests/test_spe_logs_correlation.py::test_evidence_supports_n_plus_one_hypothesis_without_stating_it`
enforces this. The hypothesis has to be *reconstructed* by correlating the deployment's
description (per-candidate DB lookups) against the query-count/latency/connection/error
cascade it precedes.

### Manual inspection

`python -m app.spe` (from `backend/`, venv active) generates the default scenario and
prints the deployment record, sample logs from each phase, and baseline-vs-degraded
metric values — see `docs/DEVELOPMENT.md`.
