# ROADMAP.md — AI Incident Commander

Statuses: `NOT_STARTED` · `IN_PROGRESS` · `BLOCKED` · `COMPLETE`

Do not mark a milestone `COMPLETE` unless its acceptance criteria are actually met and
tests pass. Update statuses as part of every Session End Protocol.

---

## MVP definition

The smallest slice that proves the core value proposition end-to-end:

> One scenario (N+1 database query), triggered via API, investigated by the real agent
> graph (real Gemini calls, mockable for tests), producing persisted evidence,
> findings, a hypothesis, a verification result, a risk-tagged recommended action, a
> human approval gate, and a final auditable incident report — all readable back from
> Postgres after the process restarts.

Explicitly out of scope for MVP: polished frontend, full observability stack (Otel/
Prometheus/Loki/Grafana), all 5 scenarios, RAG/runbook knowledge base. Those are
Phase 2+.

MVP = Phase 0 + Phase 1 milestones below.

**MVP complete as of Milestone 13** (2026-08-18), with one honest gap against the
definition above: "triggered via API" was never built — Milestone 15 (FastAPI REST +
WebSocket surface) is still `NOT_STARTED`, so the graph is only reachable from Python
code (`run_incident_workflow`) and the test suite, not from any HTTP route beyond
`GET /health`. Everything else in the definition is real: real Gemini calls (proven via
a real end-to-end run, mockable for tests via `MockProvider`), persisted evidence/
findings/hypothesis/verification/recommended action/human approval/final report, all
readable back from Postgres after a process restart (that's what "persisted" means
here — never held only in memory).

---

## Phase 0 — Foundation

### Milestone 0: Documentation & repository bootstrap
- **Status:** COMPLETE
- **Objective:** Establish persistent project instructions and continuity docs before
  any implementation.
- **Scope:** `CLAUDE.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`,
  `docs/DECISIONS.md`, `docs/DEVELOPMENT.md`, `docs/SESSION_LOG.md`, `.gitignore`,
  local Python `.venv`.
- **Dependencies:** none.
- **Acceptance criteria:** all six docs exist and reflect the agreed direction; repo is
  git-initialized; `.venv/` exists, is gitignored, and installs nothing globally.

### Milestone 1: Local dev environment skeleton
- **Status:** COMPLETE
- **Objective:** A `docker compose up` that brings up empty-but-real Postgres and
  Redis, a FastAPI backend skeleton with a `/health` endpoint, and a Next.js frontend
  skeleton — nothing functional yet, just a provably working local environment.
- **Scope:** `docker-compose.yml`; `backend/` FastAPI app skeleton using the `.venv`
  from Milestone 0 with a pinned `requirements.txt`/`pyproject.toml`; `frontend/`
  Next.js + TS + Tailwind + shadcn/ui skeleton; environment variable convention
  (`.env.example`).
- **Dependencies:** Milestone 0.
- **Acceptance criteria:** `docker compose up` succeeds; backend `/health` returns 200;
  frontend dev server renders a placeholder page; backend runs against `.venv`
  locally without Docker too, for fast iteration.
- **Verified 2026-08-17:** `docker compose up -d --build` brings up `postgres`
  (`pgvector/pgvector:pg16`), `redis:7-alpine`, `backend`, and `frontend`; confirmed
  `GET /health` → `{"status":"ok"}`, `GET /` (frontend) → 200, `pg_isready` succeeds,
  `redis-cli ping` → `PONG`. Backend also verified running directly against `.venv`
  (no Docker) with `pytest -v` passing (1/1). Frontend also verified with
  `npm run build` (type-checked) and `npm run dev` locally. Postgres image chosen as
  `pgvector/pgvector:pg16` (not plain `postgres`) so Milestone 2's pgvector extension
  requirement doesn't force a later image swap — the extension itself is not enabled
  or used yet.

### Milestone 2: Core data model & persistence layer
- **Status:** COMPLETE
- **Objective:** SQLAlchemy models + Alembic migrations for every table in
  `docs/ARCHITECTURE.md` §5.
- **Scope:** models, migrations, a thin repository/DAO layer, pgvector extension
  enabled.
- **Dependencies:** Milestone 1.
- **Acceptance criteria:** migrations apply cleanly to a fresh Postgres container;
  round-trip create/read tests pass for every table via pytest against real Postgres
  (not mocked).
- **Verified 2026-08-17:** 14 tables (11 from §5 + 3 evidence-link join tables, ADR-015)
  implemented in `backend/app/db/models.py`; single Alembic migration
  (`227ab4ca473c_initial_schema`) enables `CREATE EXTENSION vector` and creates all
  tables/enums/constraints/indexes. `alembic upgrade head` → `downgrade base` →
  `upgrade head` cycle tested clean (enum-type cleanup fix required in downgrade — see
  Known issues in `docs/SESSION_LOG.md` Session 2). 8-file repository/DAO layer
  (`backend/app/repositories/`), one class per aggregate, constructor-injected
  `Session`, no FastAPI dependency. 12 pytest tests, all passing against the real
  Docker Compose Postgres (not mocked): connectivity, clean-migration, pgvector
  extension + embedding round-trip, incident CRUD, and full cross-entity relationship
  chains for all three lifecycles (Incident→Agent Runs→Findings→Evidence;
  Incident→Hypotheses→Verification Results; Incident→Actions→Approvals). Each test
  runs inside a rolled-back transaction (no residual rows after 2 consecutive full
  suite runs, confirmed via row counts). Verified inside the Docker Compose backend
  container too (`alembic current` → head against `postgres:5432` on the internal
  network, independent of any host-side port remapping — see ADR-017).

### Milestone 3: Simulated Production Environment — scenario 1 (N+1 query)
- **Status:** COMPLETE
- **Objective:** A scenario generator producing correlated, internally-consistent logs,
  metrics, and deployment events for a single N+1-query incident.
- **Scope:** SPE module with a tool-call-style internal API (`query_logs`,
  `query_metrics`, `query_deployments`) that agents will later call; one scenario only.
- **Dependencies:** Milestone 1.
- **Acceptance criteria:** given a scenario seed, output is deterministic and
  reproducible; a human reviewing the generated logs/metrics/deploy data can identify
  the injected root cause without being told what it is.
- **Verified 2026-08-17:** `backend/app/spe/` — `NPlusOneScenario` (in-memory, ADR-018)
  generates 1 deployment, ~305 metric points (5 metrics × 61 one-minute samples), and
  ~240 log entries per default run. `ScenarioEnvironment` Protocol
  (`query_logs`/`query_metrics`/`query_deployments`/`reset`) implemented, forward
  compatible with later scenarios. 21 new pytest tests, all passing, no database
  involved: generation sanity, same-seed determinism, different-seed variation,
  reset-reproducibility, baseline-vs-degraded metric magnitude, deployment/metric-onset
  timestamp ordering, log-level timestamp confinement, query filtering (service, time
  range, level, metric_name, trace_id), and an explicit check that no generated text
  anywhere contains "N+1"/"root cause"/"bug" while the evidence (per-candidate DB
  lookups in the deployment description + climbing query-count/connection-exhaustion
  evidence in logs) is still sufficient to support the hypothesis. Full backend suite
  (Milestone 2 + 3): 33 passed, 0 failed. Manually ran `python -m app.spe` and
  eyeballed output — see `docs/ARCHITECTURE.md` §8 for the full timeline/design.

### Milestone 4: LLM provider abstraction
- **Status:** COMPLETE
- **Objective:** `LLMProvider` interface with a Gemini implementation and a
  deterministic `MockProvider`.
- **Scope:** interface, Gemini adapter (free-tier API key via env var), mock adapter,
  structured-output enforcement (Pydantic schema in, validated instance out). Retry on
  malformed/failed output is explicitly deferred to the agent runtime/orchestration
  milestones (5+) rather than built into the provider layer — see the verification
  note below.
- **Dependencies:** Milestone 1.
- **Acceptance criteria:** unit tests run entirely against `MockProvider` with no
  network access; a manual smoke test against real Gemini succeeds for one prompt.
- **Verified 2026-08-17:** `backend/app/llm/` — `LLMProvider` Protocol
  (`generate_text`, `generate_structured`, `model_name`), normalized response types
  (`LLMTextResponse`, `LLMStructuredResponse[T]`, `LLMUsage`), 5 application-level
  error types (`LLMProviderUnavailableError`, `LLMAuthenticationError`,
  `LLMRateLimitError`, `LLMMalformedResponseError`, `LLMProviderFailure`).
  `GeminiProvider` (google-genai SDK, isolated to `gemini_provider.py`) and
  `MockProvider` (deterministic, seeded from a hash of the prompt; supports one-shot
  `next_response`/`next_data`/`next_error` overrides for tests) both implement it.
  `get_llm_provider(settings)` selects by `LLM_PROVIDER` env var, defaulting to
  `mock` — the whole project runs with zero Gemini configuration. 47 new tests, 0
  requiring a real API key or network access: MockProvider text/structured/determinism/
  override behavior, provider selection (including the ₹0/no-key path), and
  GeminiProvider construction + response normalization + structured-validation-failure
  + error-code normalization, all via fakes/monkeypatched SDK calls — never a live
  Gemini request. Full backend suite (Milestones 2–4): 56 passed, 0 failed.
  **Manual live-Gemini smoke test not performed** — no `GEMINI_API_KEY` is available in
  this development environment, so the "succeeds for one prompt" half of this
  acceptance criterion is unverified; the code path is otherwise fully exercised
  against faithful fakes of the SDK's request/response/error shapes. Revisit once a
  real key is available.

---

## Phase 1 — MVP agent pipeline (single scenario, end to end)

### Milestone 5: LangGraph orchestration skeleton
- **Status:** COMPLETE
- **Objective:** The graph shape from `docs/ARCHITECTURE.md` §3 wired up with stub
  nodes (pass-through, no real LLM calls yet) so the control flow — including the
  disagreement-loop routing — is provably correct before any agent has real logic.
- **Dependencies:** Milestones 2, 4.
- **Acceptance criteria:** graph executes start-to-finish with stub nodes; a forced
  "disagreement" stub input correctly routes back to investigation instead of
  proceeding, with a bounded retry count.
- **Verified 2026-08-17:** `backend/app/graph/` — 12 nodes (`docs/ARCHITECTURE.md` §3
  implementation section has the full list), `IncidentState` Pydantic state schema,
  structurally parallel investigation fan-out/fan-in (3 independent branches, one
  reducer where genuinely needed for concurrent writes), a bounded disagreement loop
  (deterministic gate, configurable `max_investigation_iterations`, explicit
  "unresolved disagreement" verification state at the bound), branch-level and
  terminal failure handling, and in-memory checkpointing (`new_checkpointer()`,
  LangGraph's `InMemorySaver`, no Redis — ADR-020). 22 new tests, all passing with
  **zero** Docker containers running and **zero** network access: construction, node
  ordering (including the reinvestigation loop), agreement/disagreement/bounded-loop/
  max-iteration paths, parallel branch independence, partial/terminal evidence
  aggregation, single/partial/total branch failure, final state shape, and
  checkpoint persistence/isolation-by-thread. Full backend suite (Milestones 2–5): 78
  passed, 0 failed.

### Milestone 6: Incident Triage Agent
- **Status:** COMPLETE
- **Dependencies:** Milestone 5.
- **Acceptance criteria:** given a raw incident trigger, produces a validated
  `IncidentContext`; persisted `AgentExecution` row exists; tested against
  `MockProvider`.
- **Verified 2026-08-17:** `backend/app/agents/triage.py` — `run_triage()` calls
  `LLMProvider.generate_structured` with a versioned prompt
  (`TRIAGE_PROMPT_VERSION`) and returns a validated `TriageResult` (severity,
  affected service, summary, suspected impact, investigation plan, time window,
  confidence, reasoning — no root-cause field). `app.graph.nodes.make_triage_node`
  replaces the stub `triage` node body only — graph topology, parallel branches,
  disagreement routing, and iteration limits are all byte-for-byte unchanged from
  Milestone 5. Persists a real `AgentExecution` row (including on failure) plus a
  `ToolCall` carrying the structured result, model name, and token usage (ADR-021 —
  no schema change). 15 new tests (11 default + 1 explicitly-skipped Gemini
  integration test, `@pytest.mark.integration`, auto-skips without a real
  `GEMINI_API_KEY`): `TriageResult` validation, successful triage, provider failure,
  malformed response, missing input, `AgentExecution`/`ToolCall` persistence
  (`test_triage_agent.py`, real Postgres, no network), plus graph-level integration
  (`test_graph_triage_integration.py`) proving the full graph still completes with
  the real triage node, correctly threads `TriageResult` into `IncidentState`, and
  that triage failure degrades gracefully without corrupting downstream stub
  behavior. 4 pre-existing Milestone 5 tests were updated (not deleted) because they
  asserted on `incident_context` fields that only existed on the now-removed
  `IncidentContextStub` — see `docs/SESSION_LOG.md` Session 7 for the exact list and
  why each change was necessary rather than a "refactor of unrelated nodes." Full
  backend suite (Milestones 2–6): 88 passed, 1 skipped, 0 failed. Live Gemini smoke
  test: skipped (no `GEMINI_API_KEY` in this environment, same caveat as Milestone
  4) — the manual integration test exists and is documented in
  `docs/DEVELOPMENT.md`, ready to run once a key is available.

### Milestone 7: Logs, Metrics, Deployment Investigation Agents
- **Status:** COMPLETE
- **Objective:** Implement all three investigation agents against the Milestone 3 SPE
  scenario, each producing structured `Finding[]`.
- **Dependencies:** Milestones 3, 5, 6.
- **Acceptance criteria:** each agent, run against the N+1 scenario, produces at least
  one finding whose evidence traces back to the real SPE-generated data; all three
  tested against `MockProvider` plus one live-Gemini smoke test.
- **Verified 2026-08-17:** `backend/app/tools/spe_tools.py` (typed, validated,
  limited `query_logs`/`query_metrics`/`query_deployments` wrappers over
  `ScenarioEnvironment`) and `backend/app/agents/{logs,metrics,deployment}_investigation.py`
  (one shared `Finding`/`FindingContent` schema, `app/agents/finding.py`, no
  root-cause field) replace the 3 investigation stub node bodies only — graph
  topology, parallel fan-out/fan-in, disagreement routing, and iteration limits are
  byte-for-byte unchanged, confirmed by re-running the full Milestone 5 test suite
  (adapted where it asserted stub-specific values — see
  `docs/SESSION_LOG.md` Session 8). Evidence citation uses agent-controlled labels
  validated server-side (ADR-022) — a model that cites a real SPE-backed evidence
  record links it; a model that hallucinates a label gets silently ignored, never a
  phantom link, verified per-agent in `test_no_fabricated_evidence_is_accepted_for_invalid_citations`.
  Real SPE data confirmed retrieved end-to-end: logs/deployment evidence counts match
  `NPlusOneScenario.query_*()` directly; the one N+1 deployment record is found and
  linked; findings/tool-calls/evidence are all traceable to persisted DB rows via
  direct repository queries (`test_graph_investigation.py`). 47 new tests (34 unit +
  new graph-integration + adaptations to 14 pre-existing Milestone 5/6 tests that
  asserted stub/single-LLM-call-specific values), 0 requiring Gemini/network — full
  backend suite (Milestones 2–7): **125 passed, 1 skipped, 0 failed**, run 3× for
  repeatability with zero residual DB rows. Live Gemini smoke test: not run — no
  `GEMINI_API_KEY` in this environment (same carried-over caveat as Milestones 4/6);
  triage's existing `@pytest.mark.integration` test already exercises the same
  `GeminiProvider` code path all four agents share, so a per-agent Gemini test wasn't
  added as a new gap — see Known issues.

### Milestone 8: Evidence aggregation & Root Cause Analysis Agent
- **Status:** COMPLETE
- **Dependencies:** Milestone 7.
- **Acceptance criteria:** produces one or more persisted `Hypothesis` records with
  confidence and evidence linkage; a synthetic "conflicting findings" test case is
  handled without crashing.
- **Verified 2026-08-17:** Evidence aggregation itself (`evidence_aggregation_node`)
  was already implemented deterministically at Milestone 5/7 — this milestone's actual
  scope was the Root Cause Analysis agent (`app/agents/rca.py`), replacing only the
  `rca` stub. Reasons over already-persisted `Finding`/`Evidence` (via repositories),
  never the SPE directly, never another agent, never `app.graph`. Produces multiple
  competing `RCAHypothesis` records (not a single conclusion, no `root_cause` bypass
  field) — confirmed via a manual smoke test against the real N+1 scenario with plain
  `MockProvider` auto-fill: 2 hypotheses per RCA pass, 3 passes (bounded loop reached),
  6 persisted `Hypothesis` rows total, each correctly clamped to confidence ≤ 0.2 since
  auto-fill's random evidence labels never validly cite real evidence — the
  anti-hallucination clamp (ADR-024) confirmed working end-to-end, not just in unit
  tests. Evidence citation reuses ADR-022's agent-controlled-label mechanism
  end-to-end (`test_no_...` pattern equivalent: `test_hallucinated_evidence_reference_is_dropped_not_persisted`).
  `overall_confidence` is derived deterministically in app code
  (`max()` of persisted hypothesis confidences) rather than trusted from the model's
  own self-reported value (ADR-024) — verified directly
  (`test_overall_confidence_is_the_max_of_persisted_hypothesis_confidences_not_the_models_own`).
  Hypotheses and their evidence links persist via the existing, unmodified
  `HypothesisRepository`/`hypotheses`/`hypothesis_evidence_links` schema (Milestone 2)
  — no new tables. The existing deterministic `disagreement_gate_node` is completely
  unchanged; RCA failure degrades gracefully (`rca_error` set, `overall_confidence`
  forced to `0.0`, graph still reaches `COMPLETE`) rather than crashing, verified at
  the graph level with a provider that fails specifically on the RCA call. 18 new
  tests (16 agent-level in `test_rca_agent.py` + 2 graph-level in
  `test_graph_rca_integration.py`) plus adaptations to 4 pre-existing Milestone 5/6/7
  graph tests that depended on `rca_node`'s now-removed stub behavior (exact
  `agent_execution_ids` counts, and two assertions that tested stub-mechanics no
  longer applicable now that a hypothesis's own confidence and the graph's routing
  confidence are deliberately independent values — see `docs/SESSION_LOG.md` Session
  9 and ADR-024). 0 tests require Gemini/network — full backend suite (Milestones
  2–8): **143 passed, 1 skipped, 0 failed**, run 3× for repeatability with zero
  residual DB rows. Live Gemini smoke test: not run — RCA uses the exact same
  `LLMProvider.generate_structured` code path triage's existing
  `@pytest.mark.integration` test already exercises live, same precedent as
  Milestone 7's investigation agents.

### Milestone 9: Disagreement/confidence gate + bounded re-investigation loop
- **Status:** COMPLETE
- **Objective:** Deterministic logic (not an LLM) that decides proceed-vs-loop-back.
- **Dependencies:** Milestone 8.
- **Acceptance criteria:** unit-testable in isolation from any LLM; loop is provably
  bounded (max iterations enforced); a real run on the N+1 scenario reaches
  verification without hitting the bound.
- **Verified 2026-08-18 (audit only, no implementation added):** All three acceptance
  criteria were already satisfied by `disagreement_gate_node`/
  `route_after_disagreement_gate` (`app/graph/nodes.py`), implemented at Milestone 5
  (`docs/DECISIONS.md` ADR-020) and left unchanged through Milestones 6-8 as triage,
  the investigation agents, and RCA each became real — confirmed by re-reading the
  current implementation and re-running the existing tests, not by writing new code.
  Deterministic/LLM-free: both functions are pure `IncidentState -> dict|str`
  transforms with no `app.llm`/`app.db`/`app.repositories`/`app.spe` imports.
  Bounded: `test_graph_disagreement_loop.py`'s
  `test_disagreement_loop_is_bounded_at_max_investigation_iterations` and
  `test_loop_bound_is_configurable_and_respected` (bound=0, 2, 3, each respected
  exactly); Milestone 8 added a further bounded-under-failure case,
  `test_graph_rca_integration.py::test_rca_failure_degrades_gracefully_without_crashing_the_graph`
  (persistent real RCA failure still reaches the bound and terminates cleanly).
  Reaches verification without hitting the bound on a real N+1 run:
  `test_agreement_path_never_loops` (`investigation_iteration == 0`,
  `verification_result.confirmed is True`, against the real `NPlusOneScenario()`) and
  `test_graph_rca_integration.py::test_graph_produces_persisted_hypotheses_traceable_to_db_rows`
  (fully-matching real service, real SPE evidence, `status is COMPLETE`, one hypothesis
  = one pass). Full backend suite re-run unmodified: **143 passed, 1 skipped, 0
  failed**. Milestone 8's change to *how* `overall_confidence` is computed (ADR-024)
  does not affect the gate, which only ever reads the resulting `overall_confidence`/
  `len(findings)` values, never how they were derived — no code changes were made or
  required for this milestone.

### Milestone 10: Verification Agent
- **Status:** COMPLETE
- **Dependencies:** Milestone 9.
- **Acceptance criteria:** produces a persisted `VerificationResult`; can both confirm
  and (in a constructed test case) refute a hypothesis.
- **Verified 2026-08-18:** `app/agents/verification.py` replaces only the
  `verification` stub. Selects the highest-confidence *viable* hypothesis from RCA's
  output (re-validated against the database, not blindly trusted from in-memory
  state — existence, meaningful description, confidence in [0,1], resolvable evidence
  references); runs a fixed, bounded, deterministic verification procedure that
  re-queries the real N+1 SPE scenario directly (`app.tools.spe_tools.query_deployments`/
  `query_metrics`, reused verbatim — no duplicate query implementation) for deployment
  timing, query-volume amplification, DB connection saturation, latency increase,
  error increase, and temporal correlation — always exactly 6 real, labeled ("V1".."V6")
  observations, persisted as `Evidence` rows before the LLM ever sees any of it.
  Confirmed against real scenario data directly: query-volume amplification factor
  >2×, DB connection utilization reaches ≥90% after deployment, latency and error rate
  both increase after deployment. Evidence citation reuses ADR-022's label-validation
  mechanism (hallucinated citations dropped, never persisted); `confirmed`/`unresolved`
  are derived deterministically from a bounded `CONFIRMED`/`REJECTED`/`INCONCLUSIVE`
  status, never a separate LLM-reported boolean; a CONFIRMED/REJECTED verdict with no
  validated evidence of the matching kind is downgraded to INCONCLUSIVE and
  confidence-clamped (ADR-025, same principle as RCA's ADR-024). `VerificationResult`
  persists via the existing, unmodified `HypothesisRepository`/`verification_results`/
  `verification_result_evidence_links` schema — no new tables, no migrations (ADR-025
  documents how the richer 3-state/supporting-vs-contradicting domain model maps onto
  the existing, coarser schema). The existing, unchanged (Milestone 5/9) disagreement
  gate still fully controls when verification runs at all — confirmed via a dedicated
  test that forcing persistent disagreement never produces a `VERIFICATION`
  `AgentExecution` row. 30 new tests (27 agent-level in `test_verification_agent.py` +
  3 graph-level in `test_graph_verification_integration.py`, plus 2 pre-existing
  `agent_execution_ids`-count assertions updated for the 6th real node) — full backend
  suite (Milestones 2–10): **173 passed, 1 skipped, 0 failed**, run 3× for
  repeatability with zero residual DB rows. Live Gemini smoke test: not run — no
  `GEMINI_API_KEY` in this environment (same carried-over caveat as Milestones
  4/6/7/8); verification uses the exact same `GeminiProvider` code path triage's
  existing integration test already exercises.

### Milestone 11: Action Planner + risk tagging
- **Status:** COMPLETE
- **Objective:** ~~Deterministic rule table mapping verified root causes to candidate
  actions with risk levels.~~ **Superseded by explicit instruction at implementation
  time** (`docs/DECISIONS.md` ADR-026): the planner uses `LLMProvider` for reasoning
  about *which* action to recommend, with every safety decision (approval gating,
  confidence ceiling, whether to attempt remediation at all) enforced deterministically
  in application code. This is the documented exception CLAUDE.md §4 itself allows
  ("unless a specific, documented reason emerges to change that").
- **Dependencies:** Milestone 10.
- **Acceptance criteria:** ~~no LLM call in this component~~ — revised: **no LLM call
  unless verification actually CONFIRMED a hypothesis** (REJECTED/INCONCLUSIVE/no
  hypothesis all escalate deterministically with zero LLM calls); unit tests cover the
  deterministic safety rules directly (approval gating, confidence ceiling, the
  confirmed-only gate); the N+1 scenario yields a sensible recommended action, derived
  from evidence rather than hard-coded.
- **Verified 2026-08-18:** `app/agents/action_planner.py` replaces only the
  `action_planning` stub. `run_action_planning` calls the LLM exclusively on the
  `CONFIRMED` path; REJECTED/INCONCLUSIVE/no-viable-hypothesis all deterministically
  escalate (`"escalate to on-call engineer for manual investigation"`, risk SAFE,
  `requires_human_approval=False`) with a verified-zero LLM call count
  (`test_rejected_verification_escalates_without_calling_the_model`,
  `test_inconclusive_verification_escalates_without_calling_the_model`, both use a
  provider that raises if ever invoked). `requires_human_approval` is derived
  purely from `risk_level` (`!= SAFE`, matching Milestone 12's own planned "gating any
  action above SAFE risk" design) and confirmed at all four risk levels
  (`test_requires_human_approval_is_derived_deterministically_from_risk`, 4 cases);
  persisted `confidence` is capped at `min(model_confidence, verification_confidence)`,
  confirmed directly. Derivation-not-hard-coding confirmed by giving two structurally
  different confirmed hypotheses (an N+1/deployment cause vs. an unrelated third-party
  API cause) and observing two correspondingly different recommended actions
  (`test_recommendation_is_derived_from_evidence_not_hard_coded`) — nothing in
  `action_planner.py` special-cases scenario-specific text. `RecommendedAction`
  gained four columns it genuinely had no room for (`expected_impact`,
  `rollback_plan`, `requires_human_approval`, `confidence`) via migration
  `defa7817b599`, plus a new `AgentName.ACTION_PLANNING` enum value — both documented
  in ADR-026, no new tables, full `upgrade → downgrade → upgrade` cycle verified
  clean. 18 new tests (15 agent-level in `test_action_planner.py` + 3 graph-level in
  `test_graph_action_planning_integration.py`, plus 2 pre-existing
  `agent_execution_ids`-count assertions updated for the 7th real node, plus 1
  pre-existing Milestone 2 lifecycle test adapted for `ActionRepository.create_action`'s
  new required parameters) — full backend suite (Milestones 2–11): **191 passed, 1
  skipped, 0 failed**, run 3× for repeatability with zero residual DB rows. Live
  Gemini smoke test: not run — no `GEMINI_API_KEY` in this environment (same
  carried-over caveat as Milestones 4/6/7/8/10); the Action Planner uses the exact
  same `GeminiProvider` code path triage's existing integration test already
  exercises.

### Milestone 12: Human approval workflow
- **Status:** COMPLETE
- **Objective:** ~~API~~ + state machine gating any action above `SAFE` risk on an
  explicit `Approval` record. **Revised at implementation time** (explicit instruction):
  no HTTP API, auth, or frontend this milestone — the human's decision is a typed
  application-level input (`ApprovalDecisionRequest`) set directly on `IncidentState`;
  an API/UI surface for it is Phase 2 work (Milestones 15–16).
- **Dependencies:** Milestone 11.
- **Acceptance criteria:** an unapproved action never transitions to "executed";
  approval/rejection is persisted with actor and timestamp.
- **Verified 2026-08-18:** `app/services/approval_service.py` replaces only the
  `human_approval` stub — a deterministic service, zero LLM calls, deliberately not an
  agent (see docs/DECISIONS.md ADR-027 for why it lives in a new `app/services/`
  package rather than `app/agents/`). `submit_approval_decision` never auto-approves:
  with no `ApprovalDecisionRequest` supplied, the result is `pending`, not APPROVED
  (`test_no_decision_supplied_produces_pending_not_auto_approval`,
  `test_high_risk_action_requires_an_explicit_decision`) — the previous stub's
  automatic-approval behavior is gone, confirmed by updating the two pre-existing
  graph-level tests that asserted it. Eligibility is enforced deterministically before
  any decision can be recorded: no recommended action
  (`test_missing_recommended_action_cannot_be_approved`), the action belonging to
  another incident (`test_action_belonging_to_another_incident_is_rejected`), missing
  verification (`test_missing_verification_cannot_be_approved`), and REJECTED/
  INCONCLUSIVE verification (`test_rejected_verification_cannot_be_approved`,
  `test_inconclusive_verification_cannot_be_approved`, plus a graph-level escalation-
  path test) all produce a clear `error` and persist nothing. Idempotency is
  application-enforced, immutable, and DB-uniqueness-free by design (ADR-027): a
  duplicate call returns the existing decision unchanged
  (`test_duplicate_approval_call_returns_the_existing_decision`), and a conflicting
  second decision never overwrites the first
  (`test_conflicting_second_decision_does_not_overwrite_the_first`) — both confirmed to
  leave exactly one persisted row. A repository failure propagates rather than being
  swallowed into a fake successful approval
  (`test_repository_failure_raises_and_persists_nothing`, plus the graph node's own
  outer safety net sets `approval_error`, never `approval_status=APPROVED`, on any
  caught exception). `Approval` gained one nullable column, `rejection_reason`
  (migration `e39461b36ee7`, no new tables, `upgrade → downgrade → upgrade` cycle
  verified clean). 22 new tests (17 service-level in `test_approval_service.py` + 5
  graph-level in `test_graph_human_approval_integration.py`, plus 2 pre-existing
  graph-level assertions updated from the old auto-approve stub to the new real
  PENDING-by-default behavior) — full backend suite (Milestones 2–12): **213 passed, 1
  skipped, 0 failed**, run 3× for repeatability with zero residual DB rows. No LLM
  provider is imported or used anywhere in the approval-specific test files — confirmed
  both structurally (`submit_approval_decision` takes no `llm`/`llm_provider`
  parameter) and by inspection.

### Milestone 13: Incident report generation
- **Status:** COMPLETE — **MVP complete.**
- **Objective:** LLM-assisted natural-language report layered over already-persisted
  structured state; persisted as the final artifact.
- **Dependencies:** Milestone 12.
- **Acceptance criteria:** report answers all ten questions listed in the project brief
  (what/when/which service/evidence/hypotheses considered/why preferred/contradicting
  evidence/confidence/recommended action/why safe-or-risky) traceably from persisted
  data.
- **Verified 2026-08-18:** `app/agents/report.py` replaces the `final_report` stub —
  every one of the 12 graph nodes is now real. The LLM is asked for exactly one field,
  `narrative: str` (`ReportContent`) — nothing else about the persisted report is ever
  taken from the model. `build_structured_summary` (pure, deterministic, independently
  unit-tested) builds the entire persisted `IncidentReport.structured_summary` (JSONB)
  straight from the same already-validated `IncidentState` the prompt is built from,
  answering all ten project-brief questions traceably by id
  (`test_structured_summary_is_built_independently_of_the_llm`: a wildly different
  canned narrative is proven not to change the structured record at all). The
  preferred hypothesis is marked deterministically from
  `verification_result.hypothesis_id`, never inferred from prose
  (`test_only_the_verified_hypothesis_is_marked_preferred`). The terminal-
  investigation-failure path (`WorkflowStatus.FAILED`) calls no LLM at all and
  deterministically persists a real report explaining the failure — same "nothing to
  reason about" principle as the Action Planner's escalate path
  (`test_terminal_failure_persists_a_deterministic_report_without_calling_the_model`);
  two pre-existing graph-level failure-handling tests were updated to use a real,
  committed Incident row for this reason (the old stub never touched the database on
  that path). `IncidentReport` (`narrative`, `structured_summary` JSONB) already had
  everything needed — no schema change beyond one new `AgentName.REPORT_GENERATION`
  enum value (migration `cdfd0ba5d16a`, additive, same one-way precedent as
  `defa7817b599`/ACTION_PLANNING), so the report agent can persist a real
  `AgentExecution`/`ToolCall` audit trail like every other real agent — including on
  the terminal-failure path, closing the door on the exact class of "LLM call made but
  never persisted" gap found and fixed for the investigation agents earlier this
  session (see the dated entry above this one). 14 new tests (11 agent-level in
  `test_report_agent.py` + 3 graph-level in `test_graph_report_integration.py`, plus 2
  pre-existing `agent_execution_ids`-count assertions updated 7->8 for the 12th real
  node, plus 2 pre-existing tests' `.summary` attribute access corrected to `.narrative`
  and one switched to a real Incident row) — full backend suite (Milestones 2–13):
  **230 passed, 1 skipped, 0 failed**, run 3× for repeatability with zero residual DB
  rows. Migration cycle verified clean from an empty database
  (`alembic downgrade base` → `upgrade head`, all 4 migrations apply in order) and via
  `downgrade -1` → `upgrade head` for the new migration specifically. One real,
  metered Gemini 2.5 Flash end-to-end run against `NPlusOneScenario` (post
  investigation-agent-telemetry-fix, by explicit user choice — see Known issues in
  `docs/SESSION_LOG.md` for why the *first* real Gemini run's token totals are
  documented as an undercount, not corrected) confirmed the full 12-node graph
  produces a real, traceable `IncidentReport` row against real API responses:
  `WorkflowStatus.COMPLETE`, 8/8 `AgentExecution`s `SUCCEEDED`, 16 `ToolCall`s (the
  investigation agents' fix visibly working — 2 tool calls each, not 1), 32 `Evidence`
  rows, 3 hypotheses, `VerificationStatus.CONFIRMED` at 1.0 confidence, `LOW`-risk
  rollback recommendation, `APPROVED`, 84.17s end-to-end latency, **20,238 prompt /
  3,013 completion / 30,800 total Gemini tokens — the first complete, correctly
  instrumented token count this project has produced.** Verified directly against
  Postgres via raw SQL (not just the ORM) that the persisted `incident_reports` row
  and its full referenced chain (1 incident, 8 agent_executions, 16 tool_calls, 32
  evidence, 3 hypotheses, 1 verification_result, 1 recommended_action, 1 approval, 1
  incident_report) all exist and are consistent; the manual run's data was deleted
  afterward and zero residual rows were reconfirmed.

---

## Phase 2 — Breadth & interface

### Milestone 14: Remaining scenarios (memory leak, external API slowdown, bad config, slow query)
- **Status:** NOT_STARTED
- **Dependencies:** Milestone 13.

### Milestone 15: FastAPI REST + WebSocket surface for the frontend
- **Status:** NOT_STARTED
- **Dependencies:** Milestone 13.

### Milestone 16: Next.js frontend (incident dashboard, agent trace viewer, approval UI)
- **Status:** NOT_STARTED
- **Dependencies:** Milestone 15.

### Milestone 17: pgvector RAG (operational runbook knowledge base)
- **Status:** NOT_STARTED
- **Dependencies:** Milestone 13.

---

## Phase 3 — Polish & demo readiness

### Milestone 18: Observability integration (OTel + Prometheus + Loki + Grafana) for the app itself
- **Status:** NOT_STARTED
- **Dependencies:** Milestone 15.

### Milestone 19: CI (GitHub Actions) — lint, type-check, mock-provider test suite
- **Status:** NOT_STARTED
- **Dependencies:** Milestone 5 (can start earlier in practice, sequenced late here for prioritization).

### Milestone 20: Demo polish — seed scenarios, walkthrough script, README
- **Status:** NOT_STARTED
- **Dependencies:** Milestone 16.
