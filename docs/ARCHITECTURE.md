# ARCHITECTURE.md — AI Incident Commander

**Status: pre-implementation.** Nothing described here is built yet (see
`docs/ROADMAP.md`). This document describes the *target* architecture that
implementation work must converge on. Update this file only when the actual
architecture changes, per the Session End Protocol in `CLAUDE.md`.

---

## 1. System overview

AI Incident Commander has three logical parts that must not be confused with each
other, because two of them both involve "logs/metrics/observability":

1. **The Simulated Production Environment (SPE)** — a scenario generator that produces
   correlated logs, metrics, deployment events, and (optionally) traces for a fake
   incident (e.g. an N+1 query, a memory leak). This is the *data the agents
   investigate*. It is not real infrastructure and does not run real workloads.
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

Core tables (exact schema finalized at Milestone 2, recorded as a decision if it
deviates from this sketch):

- `incidents`
- `agent_executions` (agent name, execution id, incident id, started/finished, status)
- `tool_calls` (execution id, tool name, input, output, duration)
- `evidence` (source, raw payload, collected_at, linked tool_call)
- `findings` (finding, evidence refs, evidence source, confidence, reasoning summary, timestamp, agent_execution_id)
- `hypotheses` (description, confidence, supporting/contradicting evidence refs, status)
- `verification_results` (hypothesis id, outcome, reasoning, evidence refs)
- `recommended_actions` (description, risk level, rationale)
- `approvals` (action id, approver, decision, decision timestamp)
- `incident_reports` (final narrative + structured summary, generated_at)
- `runbook_chunks` (pgvector embeddings for RAG)

Redis usage (transient only, never sole source of truth):
- LangGraph short-term run state / checkpointing during an active run
- Pub/sub channel per incident for WebSocket fan-out
- Rate-limit / dedup cache for LLM calls

---

## 6. LLM provider abstraction

A single interface (e.g. `LLMProvider.generate_structured(prompt, schema) -> T`) sits
between agents and any concrete model backend. Initial implementation: Gemini. A second
implementation, `MockProvider`, returns deterministic canned/parameterized responses and
is what the test suite and CI use exclusively — no test may require a live API key.
Adding a second real provider later must not require touching agent code, only a new
adapter behind this interface.

---

## 7. Boundaries and non-goals

- No real production infrastructure is touched or represented as real; the SPE is
  explicitly synthetic.
- No agent executes a destructive action without a persisted human approval.
- No Kubernetes, Kafka, Terraform, or cloud deployment automation.
- Frontend is a demo/operational console, not a multi-tenant product — no
  multi-tenancy, billing, or org/user management is in scope unless explicitly added
  via a recorded decision.
