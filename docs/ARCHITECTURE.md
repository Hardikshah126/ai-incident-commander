# ARCHITECTURE.md — AI Incident Commander

**Status: MVP complete (Milestones 1–13); Phase 2+ remains target-only.** §5
(persistence model, Milestone 2, extended Milestones 11–13 -- see below), §8
(Simulated Production Environment, Milestone 3), §6 (LLM provider abstraction,
Milestone 4), §3 (agent graph, Milestone 5 skeleton — all 12 nodes now real: `triage`
since Milestone 6, the 3 investigation branches since Milestone 7, `rca` since
Milestone 8, `verification` since Milestone 10, `action_planning` since Milestone 11,
`human_approval` since Milestone 12, `final_report` since Milestone 13), the Tools
boundary (§3, Milestone 7), and all 7 rows of §4 (Milestone 6–11) are implemented —
see `docs/ROADMAP.md` for exact per-milestone verification notes. `human_approval`
(Milestone 12, `app/services/approval_service.py`) and `final_report` (Milestone 13,
`app/agents/report.py`) are both real but neither is one of §4's 6 fixed agents;
`human_approval` deliberately makes zero LLM calls (a deterministic service), while
`final_report` is LLM-backed for narrative prose only — its persisted structured
record is built entirely by application code, never read back from the model (see
`docs/DECISIONS.md` ADR-027/ADR-028 respectively). What remains target-only is
entirely Phase 2+ (additional scenarios, a real HTTP/WebSocket API, a functional
frontend, RAG, observability). Update this file only when the actual architecture
changes, per the Session End Protocol in `CLAUDE.md`.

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
9. The **Action Planner** maps the confirmed root cause to one recommended remediation
   action, tagged with a risk level. LLM-backed for *which* action to recommend, with
   every safety decision (approval gating, confidence ceiling, whether to attempt
   remediation at all) enforced deterministically in application code — a documented
   exception to the original "deterministic service" design (`docs/DECISIONS.md`
   ADR-026).
10. Any recommended action requires an explicit human `Approval` decision
    (`app/services/approval_service.py`, a deterministic service with zero LLM calls,
    Milestone 12) before it could ever be marked "executed" — no execution path exists
    anywhere in this project; approval only ever records a decision.
11. An `IncidentReport` is generated and persisted as the final auditable artifact
    (`app/agents/report.py`, Milestone 13). LLM-backed for narrative prose only — the
    persisted `structured_summary` (JSONB) is built entirely by application code
    directly from the same already-persisted evidence/hypothesis/verification/approval
    chain, never read back from the model (`docs/DECISIONS.md` ADR-028).
12. State changes at each step are published to a Redis pub/sub channel keyed by
    incident ID; the FastAPI WebSocket endpoint relays them to connected frontend
    clients for live progress updates.

Every one of steps 2–11 is independently replayable from Postgres state alone — the
Redis layer can be wiped without losing the audit trail.

---

## 3. Agent graph (LangGraph)

**Status: skeleton implemented at Milestone 5** (`backend/app/graph/`) — the graph
shape, state schema, parallel fan-out/fan-in, bounded disagreement loop, failure
handling, and checkpointing below are real. Every node is a deterministic stub with no
LLM calls and no SPE/database access; real agent reasoning replaces node *bodies* only,
starting Milestone 6 — the graph shape itself is not expected to change much.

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

### Implementation (Milestone 5 skeleton; Milestones 6–13 make all 12 nodes real)

**Nodes** (`app/graph/nodes.py`), matching the diagram above 1:1, plus one loop-support
node: `triage` (**real** — `app.agents.triage`, Milestone 6), `logs_investigation` /
`metrics_investigation` / `deployment_investigation` (**real** —
`app.agents.logs_investigation` / `metrics_investigation` / `deployment_investigation`,
Milestone 7; structurally parallel — each is its own node with its own incoming/
outgoing edges, not a loop inside one node), `evidence_aggregation` (still a Milestone
5 stub — deterministic, no LLM/DB, unchanged since Milestone 5), `rca` (**real** —
`app.agents.rca`, Milestone 8), `disagreement_gate` (deterministic, unchanged since
Milestone 5 — verified against Milestone 9's own acceptance criteria and found to
already satisfy them without modification, see `docs/ROADMAP.md` Milestone 9),
`prepare_reinvestigation` (increments the iteration counter and re-triggers the 3
investigation nodes — the "route back to investigation agents" arrow in the diagram),
`verification` (**real** — `app.agents.verification`, Milestone 10), `action_planning`
(**real** — `app.agents.action_planner`, Milestone 11), `human_approval` (**real** —
`app.services.approval_service`, Milestone 12; deliberately not an agent — zero LLM
calls, see that module's docstring), `final_report` (**real** — `app.agents.report`,
Milestone 13; LLM-backed for narrative prose only — see that module's docstring for
why its structured record can't be corrupted by the model). Every node in the graph is
now real; `disagreement_gate` is the only permanent deterministic stub, by design.

**State** (`IncidentState`, `app/graph/state.py`) is workflow-execution state, not a
copy of the §5 persistence schema — see `docs/DECISIONS.md` ADR-020. `incident_context`
(`TriageResult`, Milestone 6), `findings`/`*_result.finding` (`Finding`, Milestone 7),
`hypotheses` (`RCAHypothesis`, Milestone 8), `verification_result`
(`VerificationResult`, Milestone 10), `recommended_actions`
(`RecommendedActionResult`, Milestone 11), `approval_status`/`approval_id`/
`approval_timestamp`/`rejection_reason` (Milestone 12), and `final_report`
(`IncidentReportResult`, Milestone 13) now hold real output backed by real persisted
rows, referenced by id (`agent_execution_ids`, `BranchResult.finding_id`,
`BranchResult.evidence_ids`, `RCAHypothesis.hypothesis_id`,
`RCAHypothesis.supporting_evidence_ids`/`contradicting_evidence_ids`,
`VerificationResult.hypothesis_id`,
`VerificationResult.supporting_evidence_ids`/`contradicting_evidence_ids`/
`observation_ids`, `RecommendedActionResult.action_id`, `approval_id`,
`IncidentReportResult.report_id`). `approval_decision_request`
(`ApprovalDecisionRequest`, `app.services.approval_service`) is the human's input —
there is no UI/API yet, so it is set explicitly on `IncidentState` before/at graph
invocation; `None` always means "no decision yet," never an implicit approval.
`final_report` is `IncidentReportResult` (`report_id`, `incident_id`, `narrative`,
`structured_summary`, `generated_at`) — `report_id`/`generated_at` are `None` only on
the rare in-memory-only fallback when the report agent's own LLM call fails after
everything upstream already succeeded (`final_report_error` set in that case); on
every other path, including terminal investigation failure, it is a real persisted
`IncidentReport` row. `agent_execution_ids` is the one field with a reducer
(`Annotated[list[UUID], operator.add]`) — it's the only field genuinely written by
multiple parallel nodes in the same superstep; every other list field is written by
exactly one node, so no other reducers are needed. `triage_error`/`rca_error`/
`verification_error`/`action_planning_error`/`approval_error`/`final_report_error` are
a matched set — each real node that can degrade gracefully instead of crashing the
graph gets its own dedicated error field, deliberately separate from `errors` (owned
entirely by `evidence_aggregation_node`, overwritten every pass), so a triage, RCA,
verification, action-planning, approval, or report failure is never silently clobbered
by a later aggregation pass in the reinvestigation loop. `approval_error` is also set
when the action isn't *eligible* for approval yet (missing action, wrong incident,
non-confirmed verification) — see
`app.services.approval_service.submit_approval_decision`'s docstring — not only on an
outright service failure.

**Bounded disagreement loop:** `disagreement_gate` is deterministic — disagreement is
declared unless both `len(findings) >= MIN_FINDINGS_FOR_AGREEMENT` (3) and
`overall_confidence >= CONFIDENCE_THRESHOLD` (0.7). `investigation_iteration` starts
at 0 (the initial pass) and increments by 1 each time `prepare_reinvestigation` fires;
the routing function force-proceeds to `verification` once
`investigation_iteration >= max_investigation_iterations` (default 2 — i.e. up to 2
retries, 3 investigation passes total), regardless of whether disagreement resolved.
This is also the literal mechanism behind "verification only executes once the gate
routes forward" (Milestone 10's own requirement): `make_verification_node` checks
`state.disagreement` itself, and only calls the real agent when it is `False` (gate
genuinely satisfied); when the gate force-proceeded with disagreement still `True`,
verification produces the same explicit unresolved result it always has
(`unresolved=True`, `confirmed=False`, a summary naming the unresolved disagreement)
without ever calling the LLM or the SPE — see the Verification Agent subsection below.

**Failure handling:** each investigation branch reports its own
`BranchResult(status=SUCCEEDED|FAILED, ...)`; `evidence_aggregation` reads all three
and aggregates whatever succeeded. Zero successful findings is a *terminal* failure
(`status=FAILED`, routes straight to `final_report`, skipping RCA/verification/
action-planning/approval entirely); one or two failed branches is *partial* — the
graph continues with the reduced evidence set like any other disagreement-eligible
state. If RCA itself fails (LLM failure, malformed response, or a persistence
failure), `make_rca_node`'s outer safety net (the same broad-except/commit-or-rollback
pattern as `make_triage_node`/`make_investigation_node`) sets `rca_error` and an
explicit `overall_confidence=0.0` rather than crashing the graph or leaving a stale
confidence in place — `0.0` reliably fails `disagreement_gate`'s threshold check,
so a failed RCA pass is routed exactly like a genuinely low-confidence one (loop back
if iterations remain, otherwise proceed to verification with the disagreement left
explicitly unresolved). If verification itself fails (SPE tool failure, LLM failure,
malformed response, or persistence failure), `make_verification_node`'s identical
outer safety net sets `verification_error` and an explicit `INCONCLUSIVE`/
`unresolved=True` result — the graph never reports a successful verification after an
internal failure. If action planning itself fails, `make_action_planning_node`'s
identical outer safety net sets `action_planning_error` and leaves
`recommended_actions` empty rather than crashing the graph or looking like a plan was
produced. Action planning also has its own internal, non-failure short-circuit: when
verification did not `CONFIRM` a hypothesis, it deterministically escalates without
ever calling the LLM at all — see the Action Planner subsection below.

**Checkpointing:** `app/graph/checkpoint.py`'s `new_checkpointer()` — LangGraph's
built-in `InMemorySaver`, process-local only. No Redis (see ADR-020); Redis-backed
checkpointing remains a documented future option in §5's Redis usage list, not
implemented until a milestone actually needs cross-restart/long-lived resumption.

**Boundaries:** every node except the 7 real ones still imports nothing from
`app/db/`, `app/repositories/`, `app/llm/`, `app/spe/`, or `app/tools/`. Each real
agent's implementation lives entirely in its own `app/agents/<name>.py` module (only
imports `LLMProvider`, the relevant repositories, and — for investigation and
verification agents — `app/tools/spe_tools.py`; never a concrete provider, never a
`Session`, never SPE internals, and — for RCA — never `app/graph` at all, since it
reasons only over already-persisted `Finding`/`Evidence` rows via repositories, not
over `IncidentState` or `BranchResult` directly; see the RCA Agent subsection below).
The one place `app/graph/` itself touches infrastructure is `graph.py`'s
`build_graph`, which wires a real `LLMProvider` (`get_llm_provider()`, Milestone 4), a
`ScenarioEnvironment` (`NPlusOneScenario()` by default, Milestone 3/ADR-023), and a DB
session factory (`SessionLocal`) into `nodes.make_triage_node` /
`nodes.make_investigation_node` / `nodes.make_rca_node` / `nodes.make_verification_node`
/ `nodes.make_action_planning_node` at graph-construction time — this is the
composition root, not a node body containing
infrastructure logic. `make_investigation_node` is one shared factory parametrized by
which agent's run-function to call, since the wiring (persist the execution, catch the
branch's own failure, build a `BranchResult`) is identical across all three
investigation branches — only each agent's own module decides what tool to call and
what prompt to build.

### Triage Agent (`app/agents/triage.py`, Milestone 6)

The first real, LLM-backed agent. Given `raw_trigger` (a dict — the same shape as
`Incident.raw_trigger`, §5), calls `LLMProvider.generate_structured` with a versioned
system prompt (`TRIAGE_PROMPT_VERSION`) and returns a `TriageResult` — severity,
affected service, summary, suspected impact, an investigation plan (free-text areas
the model recommends, not a copy of the graph's own fixed 3-branch
`investigation_plan`), an optional time window, confidence, and a reasoning summary.
**No root-cause field** — the prompt explicitly forbids diagnosing; that's Milestone 8
(Root Cause Analysis)'s job, after real evidence exists.

Persistence: a real `AgentExecution` row (`agent_name=TRIAGE`) for every call,
including failed ones. The structured result, model name, and token usage are
recorded as a `ToolCall` (`tool_name="llm.generate_structured"`) under that execution
— not a new column or table; see `docs/DECISIONS.md` ADR-021 for why `tool_calls` was
the right existing boundary to reuse.

Failure handling: `run_triage` catches `LLMProviderError` (any of the 5 types, §6) and
a `TriageInputError` (empty `raw_trigger`), marks the execution `FAILED` with the
error message, and re-raises. `app.graph.nodes.make_triage_node` is the outer,
deliberately broad safety net — it catches *any* exception from `run_triage`
(including a persistence failure, e.g. `incident_id` not referencing a real `Incident`
row) and degrades the workflow gracefully: `incident_context` stays `None`,
`triage_error` is set to a human-readable message, and the graph continues through the
(unconditional, still-stub) investigation branches exactly as it would after any other
non-triage failure. The workflow never looks silently successful after a triage
failure — inspect `state.triage_error`.

### Tools (`app/tools/spe_tools.py`, Milestone 7)

**"Agents reason over evidence. Tools retrieve evidence."** — the boundary is a
literal module boundary, not just a convention. `query_logs`/`query_metrics`/
`query_deployments` are typed, input-validated wrapper functions over `app/spe/base.py`'s
`ScenarioEnvironment` Protocol: they validate the time window (`start <= end`) and the
requested `limit` (positive, capped at `MAX_RESULT_LIMIT=200`), call only the
Protocol's public `query_*` methods (never a concrete scenario's internals, e.g.
`NPlusOneScenario`'s private `_logs`/`_metrics`/`_deployments` lists), and truncate to
the limit before returning. No LLM import, no agent import, no database import here —
pure functions, independently unit-tested (`backend/tests/test_spe_tools.py`) against a
real `NPlusOneScenario`, never mocked.

This is also what keeps a single tool call from becoming "the entire SPE dataset in
one giant prompt": the Metrics agent (below) queries each of the 5 metrics separately
with its own limit, then summarizes deterministically before it ever reaches a
prompt — the LLM never sees a raw multi-hundred-point time series.

### Investigation agents (`app/agents/{logs,metrics,deployment}_investigation.py`, Milestone 7)

All three share one structured output shape (`app/agents/finding.py`) and one flow:
call the relevant tool(s) above with the incident's service/time window (from
`TriageResult`, or unfiltered if triage failed/produced nothing usable), persist each
retrieved item as an `Evidence` row (§5) under a `ToolCall` recording the query
itself, ask `LLMProvider.generate_structured` to interpret the evidence (never asked
to self-report which agent it is, and never given a root-cause field to fill in —
`FindingContent`/`Finding`, ADR-022), then persist a `Finding` linked only to the
evidence the model validly cited.

**Instrumentation note (fixed after Milestone 12):** each investigation agent's
`AgentExecution` now persists **two** `ToolCall` rows, not one — the SPE query
(`spe.query_logs`/`spe.query_metrics`/`spe.query_deployments`) *and* a second
`llm.generate_structured` row (same `{result, model, usage}` shape and `duration_ms`
timing as Triage/RCA/Verification/Action Planning, above). Through Milestone 12, the
three investigation agents called `LLMProvider.generate_structured` for their
`Finding` but never persisted that call as its own `ToolCall` — the real API request
happened and was billed/counted by the provider, but its model name and `LLMUsage`
(prompt/completion/total tokens) were never written to the database, silently
undercounting any query that aggregates token usage per incident. Discovered during a
real-Gemini end-to-end run's metrics review (not a schema or behavior bug — evidence,
findings, and citations were always correct); fixed by adding the same
`add_tool_call(tool_name="llm.generate_structured", ...)` call every other real agent
already made, timed with the same `time.monotonic()` pattern. No schema change, no new
column, no prompt/schema/routing change — purely an added persistence call.

- **`FindingContent`** (what the LLM generates): `summary`, `confidence` (0–1),
  `evidence_refs` (citation labels, see below), `reasoning_summary`. **`Finding`**
  extends it with `source` ("logs"/"metrics"/"deployment"), filled in by the agent
  itself after the call, not asked of the model.
- **Evidence citation, not blind trust (ADR-022):** each agent labels the evidence it
  shows the model ("E1", "E2", ...) and keeps its own label→`Evidence.id` mapping.
  After the response returns, only labels present in that mapping become
  `finding_evidence_links` rows — a label the model invents is silently dropped, never
  linked, never raises. See
  `backend/tests/test_*_investigation_agent.py::test_no_fabricated_evidence_is_accepted_for_invalid_citations`.
- **Logs** (`LOGS_QUERY_LIMIT=20`): one `Evidence` row per retrieved `LogEntry`. Prompt
  instructs the model to look for error/timeout patterns, temporal escalation, and
  cite specific entries — not just summarize them.
- **Metrics** (`METRICS_QUERY_LIMIT_PER_METRIC=30`, queried once per `MetricName`):
  each series is summarized deterministically (count/first/last/min/max — plain
  Python, not the LLM, per CLAUDE.md §5) before the prompt is built. One `Evidence`
  row per metric name *always*, even with zero points found — a fixed, known set of 5
  series, so "we checked db_query_count here and found nothing" is itself faithful
  evidence of absence, not a fabricated claim (unlike logs/deployments, which are
  open-ended event streams where zero matches means zero evidence rows).
- **Deployment** (`DEPLOYMENTS_QUERY_LIMIT=5`): one `Evidence` row per
  `DeploymentEvent`. The prompt explicitly forbids claiming a deployment *caused* the
  incident — only timing, service, commit/version, changed files, and temporal
  relationship to the incident window.

Persistence and failure handling follow triage's exact pattern: a real
`AgentExecution` per call (including failed ones), the tool call recorded, and
`app.graph.nodes.make_investigation_node` (one shared factory, not three copies) as
the same kind of broad outer safety net — a branch's own failure becomes a
`BranchResult(status=FAILED, ...)`, never a crashed graph or a corrupted sibling
branch. `IncidentState.force_branch_failures` (ADR-020) is checked before a real agent
ever runs, so a test-forced failure never touches the database.

### Root Cause Analysis Agent (`app/agents/rca.py`, Milestone 8)

Synthesizes the three investigation agents' persisted `Finding`s/`Evidence` into
*multiple competing* root-cause hypotheses — never a single conclusion, never a
`root_cause` field bypassing the hypothesis list. Reasons only over already-persisted
data: it never queries the SPE, never calls another agent module, and never opens a
`Session` directly (same layering as every other agent). It also never imports
`app.graph` at all — `InvestigationBranchOutcome` (a minimal, agent-local NamedTuple:
branch name, success/failure, `finding_id`, error) is how
`app.graph.nodes.make_rca_node` hands it what it needs, so this module has no
knowledge that a LangGraph state object exists.

- **Evidence package (`build_evidence_package`):** bounded and deterministic by
  construction — for each investigation branch, it pulls only the `Evidence` rows a
  branch's *own persisted* `Finding` already cited (Milestone 7's own citation
  validation, via `finding_evidence_links`), never a broader query, never an unrelated
  historical row. A failed branch (or a finding whose record can't be located) is
  rendered plainly as missing evidence in the prompt ("this branch's investigation
  FAILED: ...") rather than silently omitted — the model is instructed to treat that
  as a gap, not as evidence of absence.
- **Evidence citation, reusing ADR-022's mechanism:** the package labels each evidence
  item it assembles ("RE1", "RE2", ...) fresh for that one RCA call and keeps its own
  label→`Evidence.id` map; `RCAHypothesisContent.supporting_evidence_refs`/
  `contradicting_evidence_refs` cite these labels, and only labels present in the map
  become `hypothesis_evidence_links` rows (`SUPPORTING`/`CONTRADICTING`, §5) — a
  hallucinated or invalid label is silently dropped, never linked.
- **`RCAHypothesisContent`** (what the LLM generates, per hypothesis): `description`,
  `confidence` (0–1), `supporting_evidence_refs`, `contradicting_evidence_refs`,
  `reasoning_summary`, `assumptions` — enough structure for a later Verification agent
  to independently test the hypothesis, not just read a summary of it.
  **`RCAResultContent`** wraps a list of these (`min_length=1`) plus
  `unresolved_questions` and the model's own self-reported `overall_confidence`/
  `disagreement` — both informational only, never trusted as authoritative (see
  below and ADR-024).
- **Confidence validation outside the LLM (ADR-024):** a hypothesis persisted with
  zero *validated* supporting evidence has its confidence clamped to
  `MAX_CONFIDENCE_WITHOUT_SUPPORTING_EVIDENCE` (0.2) regardless of what the model
  itself claimed — a hallucinated citation and a genuinely absent one are handled
  identically. `IncidentState.overall_confidence` (what `disagreement_gate_node`
  actually reads — unchanged since Milestone 5/7) is derived as the `max()` of the
  *persisted* (already-clamped) hypotheses' confidences, never the model's own
  self-reported `overall_confidence` field.
- **`RCAHypothesis`** (`app/agents/rca.py`, what `IncidentState.hypotheses` holds):
  `RCAHypothesisContent`'s fields plus the persisted `hypothesis_id` and the
  evidence citations resolved to real, validated `Evidence.id`s — never raw labels,
  never an LLM-invented UUID.

Persistence: a real `AgentExecution` (`agent_name=ROOT_CAUSE_ANALYSIS`) per call, the
structured LLM call recorded as a `ToolCall` (same `ADR-021` boundary as every other
agent), then one `Hypothesis` row per hypothesis (`incident_id` FK — hypotheses are
scoped to the incident, not to the RCA `AgentExecution`, since §5's schema was already
fixed at Milestone 2) plus `HypothesisEvidenceLink` rows for its validated citations.
Failure handling: `app.graph.nodes.make_rca_node` is the same kind of broad outer
safety net as `make_triage_node`/`make_investigation_node` — an RCA failure sets
`IncidentState.rca_error` and an explicit `overall_confidence=0.0` (see Failure
handling above) rather than crashing the graph or leaving stale state in place.
`force_low_confidence_until_iteration` (ADR-020) still overrides the *routing*
confidence for deterministic loop testing, but — unlike `force_branch_failures`, which
skips a real investigation call entirely — RCA always actually runs for real; only the
value used for routing is overridden afterward, so the real hypothesis-generation and
evidence-linking behavior is still exercised on every graph-level test run.

### Verification Agent (`app/agents/verification.py`, Milestone 10)

Answers a different question from RCA's: RCA asks "what might have caused this?" by
reasoning over already-persisted findings/evidence; verification asks "can we test
whether that explanation is consistent with observable evidence?" by going back to the
Milestone 3 SPE — through the same typed `app.tools.spe_tools.query_deployments`/
`query_metrics` wrappers the investigation agents use (no duplicate query
implementation) — and running a small, fixed, deterministic procedure specifically
chosen to corroborate or refute *one* hypothesis, before ever asking the LLM anything.
This is also the module's core anti-hallucination boundary, split into three
explicitly separate stages: (1) real observations, retrieved and computed by
application code; (2) LLM interpretation of those observations; (3) a final status
derived deterministically from that interpretation, never trusted as a raw boolean.

- **Hypothesis selection (`select_hypothesis_to_verify`):** the highest-confidence
  *viable* hypothesis from `IncidentState.hypotheses`, never blindly the highest
  confidence in the raw list. Viability is re-checked against the database rather than
  trusted from the in-memory object (state can be checkpointed/deserialized between
  graph passes): the hypothesis must actually be persisted for this incident, have a
  non-empty description, have confidence genuinely in `[0, 1]`, and every evidence id
  it cites must still resolve to a real `Evidence` row. No viable candidate → an
  explicit `INCONCLUSIVE` result with `hypothesis_id=None` — never an invented
  hypothesis, and (since `verification_results.hypothesis_id` is `NOT NULL`) nothing
  is persisted to that table in this case, only the `AgentExecution` recording that
  selection was attempted and found nothing viable.
- **Verification procedure (`build_verification_package`):** always exactly 6 real
  observations, each persisted as its own `Evidence` row (`source="verification"`,
  distinguishing it from investigation agents' `"logs"`/`"metrics"`/`"deployment"`
  evidence — see "RCA evidence vs. verification observations" below) and labeled
  "V1".."V6" before the LLM ever sees any of it: one `query_deployments` call (the
  temporal anchor for everything else) plus one `query_metrics` call each for
  `db_query_count` (query-volume amplification), `db_connection_utilization_pct`
  (connection saturation), `latency_p99_ms` (latency increase), and `error_rate`
  (error increase), plus one derived temporal-correlation summary. Deterministic,
  plain-Python before/after relationships (CLAUDE.md §5) are computed for each metric
  around the deployment-time anchor — mean before vs. after, whether it increased,
  amplification factor (`after_mean / before_mean`, "amplified" at ≥2×), and (for
  connection saturation specifically) the post-deployment *max*, not just the mean,
  since a gradually-ramping metric can have a modest average while still genuinely
  reaching a saturated level ("saturated" at ≥90%). The LLM interprets these
  already-computed facts; it never recomputes them.
- **Evidence citation, reusing ADR-022's mechanism:** `VerificationContent.supporting_evidence_refs`/
  `contradicting_evidence_refs` cite "V_n" labels from the package's own label→
  `Evidence.id` map; a label the model invents that doesn't match anything shown to it
  is silently dropped, never linked (`backend/tests/test_verification_agent.py::test_hallucinated_citation_is_dropped_not_persisted`).
- **Status consistency, never a raw LLM boolean (ADR-025):** `VerificationContent` has
  no `confirmed` field at all — only a bounded `status` (`CONFIRMED`/`REJECTED`/
  `INCONCLUSIVE`, `app.agents.verification.VerificationStatus`). Application code
  derives `confirmed`/`unresolved` purely from `status`
  (`CONFIRMED→confirmed=True`, `REJECTED`/`INCONCLUSIVE→confirmed=False`,
  `INCONCLUSIVE→unresolved=True`), so there is no separate boolean the model could
  report inconsistently. A `CONFIRMED` verdict with zero validated supporting
  citations, or a `REJECTED` verdict with zero validated contradicting citations, is
  downgraded to `INCONCLUSIVE` and its confidence clamped to
  `MAX_CONFIDENCE_WITHOUT_VALIDATED_OBSERVATIONS` (0.2) — the same
  don't-trust-an-unsupported-strong-claim principle as RCA's confidence clamp
  (ADR-024), applied to verification.

**RCA evidence vs. verification observations:** these are deliberately different
things, not two names for the same data. RCA evidence (`Evidence.source` = `"logs"`/
`"metrics"`/`"deployment"`) is what the *investigation* agents retrieved once, during
the initial (or a looped) investigation pass, and is what RCA reasons over
secondhand — it never re-queries the SPE itself. Verification observations
(`Evidence.source = "verification"`) are retrieved *fresh*, specifically to test one
selected hypothesis, via a targeted, fixed, deployment-anchored procedure — not a
repeat of the original investigation. The same underlying SPE data can appear in both
(e.g. the same deployment event), but they are independent evidence chains with
independent `AgentExecution`/`ToolCall` provenance, which is exactly what makes
verification a genuine independent check rather than RCA re-reading its own homework.

Persistence: a real `AgentExecution` (`agent_name=VERIFICATION`) per call; the 6
observation-gathering `ToolCall`s (`spe.query_deployments`/`spe.query_metrics`, same
naming as the investigation agents' tool calls since the same underlying tools are
called) plus the structured LLM call (`llm.generate_structured`, ADR-021); one
`VerificationResult` row (only when a hypothesis was actually verified) via the
existing, unmodified `HypothesisRepository.add_verification_result`, with
`VerificationResultEvidenceLink` rows for the cited evidence. `REJECTED` and
`INCONCLUSIVE` both persist as `VerificationOutcome.REFUTED` (the schema's only
"not confirmed" value) and the supporting/contradicting split persists as one flat
linked set — the full-fidelity 3-state status and the split are preserved in
`IncidentState`/the `ToolCall` audit trail, not in new schema (ADR-025; no database
changes were made for this milestone). Failure handling:
`app.graph.nodes.make_verification_node` is the same kind of broad outer safety net
as the other real nodes — a verification failure (SPE tool failure, LLM failure,
malformed response, or persistence failure) sets `IncidentState.verification_error`
and an explicit `INCONCLUSIVE`/`unresolved=True` result rather than crashing the graph
or looking like a successful verification. `state.disagreement` is checked *before*
any of this runs at all — see "Bounded disagreement loop" above.

### Action Planner (`app/agents/action_planner.py`, Milestone 11)

CLAUDE.md §4 designates the Action Planner "a deterministic service, not an LLM
agent, unless a specific, documented reason emerges to change that." Milestone 11's
own task instructions are that documented reason (`docs/DECISIONS.md` ADR-026,
recorded per CLAUDE.md's own requirement): the planner uses `LLMProvider` to reason
about *which* remediation to recommend and how risky it is, while every safety
decision remains deterministic, application-owned code. It never executes anything —
no rollback tool or deployment API exists anywhere in this codebase — its prompt
explicitly forbids the model from claiming otherwise, and it takes the
already-produced `RCAHypothesis`/`VerificationResult` directly rather than
re-reading Evidence itself (verification's own `reasoning_summary` is the
evidentiary basis for remediation).

- **Confirmed-only gate, structurally enforced:** the LLM is called *only* when
  `verification_result.status is CONFIRMED`. REJECTED, INCONCLUSIVE, and
  no-viable-hypothesis (`hypothesis_id=None`) all deterministically produce the same
  safe escalation (`"escalate to on-call engineer for manual investigation"`, risk
  `SAFE`, `requires_human_approval=False`, confidence `0.0`) with **zero LLM calls** —
  this is how "unverified hypotheses cannot produce a confident remediation
  recommendation" and "failed verification cannot produce a successful remediation
  state" are enforced: structurally, not by prompt instruction alone.
- **`ActionPlanContent`** (what the LLM generates, only on the confirmed path):
  `action`, `rationale`, `risk_level` (`app.db.models.RiskLevel`, reused directly —
  no domain-level duplicate needed, since it maps 1:1 with no lossy conversion, unlike
  `VerificationOutcome`), `expected_impact`, `rollback_plan`, `confidence`. No
  `requires_human_approval` field — the model is never asked for it.
- **Deterministic safety rules, never trusted from the LLM:** `requires_human_approval`
  is derived purely from `risk_level` (`!= SAFE` → `True`) — matching
  `docs/ROADMAP.md` Milestone 12's own planned design ("gating any action above SAFE
  risk"), a strict superset of "high-risk actions always require approval." The
  persisted `confidence` is capped at `min(model_confidence, verification_result.confidence)`
  — a remediation can never look more certain than the diagnosis it rests on, even on
  the confirmed path where verification's own confidence may still be modest.
- **Derived from evidence, not hard-coded:** the prompt contains only the confirmed
  hypothesis's description/reasoning and verification's own reasoning — nothing in
  `action_planner.py` special-cases "N+1," "rollback," or any other scenario-specific
  text; a rollback recommendation for the N+1 scenario (or any other concrete
  recommendation for any other confirmed cause) is something the model derives from
  that context, verified by `backend/tests/test_action_planner.py::test_recommendation_is_derived_from_evidence_not_hard_coded`
  (a differently-caused hypothesis produces a differently-shaped recommendation).

Persistence: a real `AgentExecution` (`agent_name=ACTION_PLANNING`) per call
(including the escalate path, which still records a `ToolCall`
(`tool_name="action_planner.select_strategy"`) describing why it escalated, just
never an `llm.generate_structured` call); one `RecommendedAction` row via the
existing, now-extended `ActionRepository.create_action` (ADR-026 added
`expected_impact`/`rollback_plan`/`requires_human_approval`/`confidence` columns —
migration `defa7817b599` — since, unlike Milestone 10's situation, there was
genuinely no existing column for this structured data to live in). Failure handling:
`app.graph.nodes.make_action_planning_node` is the same kind of broad outer safety
net as every other real node — a planning failure (LLM, malformed response, or
persistence) sets `IncidentState.action_planning_error` and leaves
`recommended_actions` empty rather than crashing the graph or looking like a plan
was produced.

### Human Approval (`app/services/approval_service.py`, Milestone 12)

Deliberately not one of §4's 6 agents, and not the Action Planner's kind of exception
either — a deterministic service that makes **zero LLM calls**. `submit_approval_decision`
loads the `RecommendedAction` via `ActionRepository`, verifies it belongs to the
incident, returns any already-persisted `Approval` unchanged (immutable idempotency —
no DB uniqueness constraint, enforced in application code, ADR-027), verifies
verification actually `CONFIRMED` a hypothesis, and only then persists a new
`Approval` from an explicit `ApprovalDecisionRequest` — never auto-approving. It never
executes the action; no execution path exists anywhere in this codebase. See
`docs/DECISIONS.md` ADR-027 for why it lives in `app/services/`, not `app/agents/`.

### Final Report Agent (`app/agents/report.py`, Milestone 13)

LLM-backed, but for narrative prose only. `ReportContent` (what the LLM generates) has
exactly one field, `narrative: str` — no other field exists for the model to fill.
`build_structured_summary` (pure, deterministic, independently unit-tested) builds the
entire persisted `IncidentReport.structured_summary` (JSONB — answering the project
brief's ten questions: what/when/which service/evidence/hypotheses considered/why
preferred/contradicting evidence/confidence/recommended action/why safe-or-risky)
directly from the same already-validated `IncidentState` inputs the prompt is built
from — nothing in it is ever read from the model's response, so an imperfect or
oddly-phrased narrative can never corrupt the audited record (`docs/DECISIONS.md`
ADR-028, the same "deterministic code over LLM reasoning" pattern ADR-024 applied to
RCA confidence, taken to its limit here).

- **Terminal-investigation-failure path calls no LLM at all:** when every investigation
  branch failed (`WorkflowStatus.FAILED`), there is no finding, hypothesis, or
  verification for a model to reason about — same principle as
  `action_planner._escalate_without_calling_the_model`. `_terminal_failure_report`
  deterministically persists a real `IncidentReport` explaining the failure instead,
  recording a `report.terminal_failure` `ToolCall` in place of an LLM call.
- **`preferred` hypothesis marking:** each entry in `structured_summary.hypotheses_considered`
  carries a deterministic `preferred: bool`, `True` only for the hypothesis
  `verification_result.hypothesis_id` actually confirmed — never inferred from the
  model's prose.
- **Approval decision:** recorded as `"APPROVED"`/`"REJECTED"`/`"PENDING"` in
  `structured_summary.approval`, taken directly from `IncidentState.approval_status`
  (`ApprovalDecision`, reused 1:1 with no lossy conversion, same as `RiskLevel`) —
  never inferred or restated by the model.

Persistence: a real `AgentExecution` (`agent_name=REPORT_GENERATION`, migration
`cdfd0ba5d16a` — additive enum value, same one-way precedent as
`defa7817b599`/ACTION_PLANNING) per call, on *every* path including terminal failure
(two pre-existing failure-handling tests were updated to use a real, committed
`Incident` row for this reason — the old stub never touched the database at all); one
`IncidentReport` row (`narrative`, `structured_summary`) via the existing, unmodified
`ReportRepository.create` — `IncidentReport` already had everything Milestone 13
needed, no schema change beyond the one enum value. Failure handling:
`app.graph.nodes.make_final_report_node` is the same kind of broad outer safety net as
every other real node — a report-generation failure (LLM, malformed response, or
persistence) sets `IncidentState.final_report_error` and returns an in-memory-only
fallback (`IncidentReportResult.report_id=None`) rather than crashing the graph or
fabricating a persisted row.

---

## 4. Agent responsibilities

| Agent | Type | Input | Output |
|---|---|---|---|
| Incident Triage | **LLM — implemented, Milestone 6** | raw incident trigger (dict) | structured `TriageResult` (severity, affected service, summary, suspected impact, investigation plan, time window, confidence, reasoning) — see `app/agents/triage.py` above |
| Logs Investigation | **LLM + tools — implemented, Milestone 7** | `TriageResult` (or none) | structured `Finding` (source="logs") from log evidence — see Investigation agents above |
| Metrics Investigation | **LLM + tools — implemented, Milestone 7** | `TriageResult` (or none) | structured `Finding` (source="metrics") from metrics evidence |
| Deployment Investigation | **LLM + tools — implemented, Milestone 7** | `TriageResult` (or none) | structured `Finding` (source="deployment") from deploy/change evidence |
| Root Cause Analysis | **LLM — implemented, Milestone 8** | persisted `Finding[]`/`Evidence` (via repositories, not the SPE) | multiple competing `RCAHypothesis[]` with confidence + supporting/contradicting evidence links — see Root Cause Analysis Agent above |
| Verification | **LLM + tools — implemented, Milestone 10** | highest-confidence viable `RCAHypothesis` + fresh SPE re-query | `VerificationResult` (CONFIRMED/REJECTED/INCONCLUSIVE + confidence + supporting/contradicting observations + reasoning) — see Verification Agent above |
| Action Planner | **LLM + deterministic safety rules — implemented, Milestone 11 (ADR-026)** | confirmed `RCAHypothesis` + `VerificationResult` | structured `RecommendedActionResult` (action, rationale, risk level, expected impact, rollback plan, `requires_human_approval`, confidence) — see Action Planner above |

RAG usage: investigation and root-cause agents may retrieve relevant runbook/knowledge
snippets from a pgvector-backed store (operational knowledge base) as additional context
— this is retrieval into the prompt, not a substitute for structured evidence.

---

## 5. Persistence model (Postgres — source of truth)

**Status: implemented at Milestone 2** (`backend/app/db/models.py`, migration
`backend/alembic/versions/227ab4ca473c_initial_schema.py`), extended at Milestone 11
(migration `defa7817b599_add_action_planner_fields.py` — four new `recommended_actions`
columns plus a new `AgentName.ACTION_PLANNING` enum value; ADR-026). 14 tables — the
11 below plus 3 join tables that give the "evidence refs" relationships a concrete
relational shape (see `docs/DECISIONS.md` ADR-015). All PKs are UUIDs
(Python-generated, not DB-generated). All FKs are `ON DELETE CASCADE`. `confidence`
columns have a `0 <= x <= 1` check constraint.

- `incidents` — title, raw_trigger (JSONB), status, service, severity, detected_at,
  created_at, updated_at
- `agent_executions` — incident_id (FK), agent_name, status, started_at, finished_at,
  error_message, created_at
- `tool_calls` — agent_execution_id (FK), tool_name, input/output (JSONB), duration_ms.
  Also used for agents' structured LLM calls themselves (`tool_name="llm.generate_structured"`,
  `output` carrying `{result, model, usage}`), not only SPE queries — see ADR-021.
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
  expected_impact, rollback_plan, requires_human_approval, confidence (0-1 checked,
  Milestone 11/ADR-026 — the initial schema had no room for the last four columns),
  created_at
- `approvals` — action_id (FK), approver, decision, rejection_reason (nullable —
  Milestone 12/ADR-027, only meaningful on a REJECTED decision), decided_at. No unique
  constraint on action_id — one-decision-per-action is enforced by
  `app.services.approval_service`, not the schema (ADR-027).
- `incident_reports` — incident_id (FK, unique — one report per incident), narrative,
  structured_summary (JSONB), generated_at. Populated for real since Milestone 13
  (`app/agents/report.py`) — no schema change was needed; this table already had
  everything the real report required (ADR-028).
- `runbook_chunks` — content, embedding (`pgvector`, 384 dimensions — see
  `docs/DECISIONS.md` ADR-016), source, created_at

FK ownership follows the three investigation-lifecycle chains directly: incidents own
`agent_executions`, `hypotheses`, `recommended_actions`, and `incident_reports`
(one-to-one); `findings` and `tool_calls`/`evidence` hang off `agent_executions` (not
directly off `incidents`); `verification_results` hang off `hypotheses`; `approvals`
hang off `recommended_actions`.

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
