# DECISIONS.md — AI Incident Commander

Architecture Decision Records. Append new decisions at the bottom; never edit history —
if a decision is superseded, record a new ADR that says so and cross-reference it.

---

## ADR-001: Gemini as initial LLM provider, behind a provider abstraction
- **Date:** 2026-08-17
- **Context:** Need an LLM for hypothesis generation, evidence interpretation, and
  report writing, within a ₹0 budget.
- **Alternatives considered:** OpenAI API (paid, no meaningful free tier), local
  open-weight models via Ollama (no API cost but heavier local resource footprint and
  weaker structured-output reliability for this use case).
- **Rationale:** Gemini has a usable free tier and strong structured-output support.
  Wrapping it behind an `LLMProvider` interface avoids lock-in and satisfies the
  "provider abstraction so another LLM can be added later" requirement.
- **Consequences:** Free-tier rate limits are a real constraint on demo/test design
  (see risks in the Milestone 0 session log entry). All tests must run against a mock
  implementation, never live Gemini, to stay fast and free.

## ADR-002: LangGraph for agent orchestration
- **Date:** 2026-08-17
- **Context:** Need controlled, stateful, branchable multi-agent orchestration
  including a bounded re-investigation loop on disagreement.
- **Alternatives considered:** Hand-rolled orchestration (full control, more code to
  maintain and test); other agent frameworks (less alignment with the "structured,
  auditable state machine" requirement).
- **Rationale:** LangGraph's explicit state graph model maps directly onto the required
  agent graph (§3 of ARCHITECTURE.md), including conditional routing for the
  disagreement gate, and integrates with Postgres/Redis for checkpointing.
- **Consequences:** Adds a framework dependency; graph shape and state schema become a
  first-class design artifact that must stay in sync with ARCHITECTURE.md.

## ADR-003: PostgreSQL as sole source of truth; Redis strictly transient
- **Date:** 2026-08-17
- **Context:** Auditability requires every incident's full investigation to be
  replayable after a restart.
- **Alternatives considered:** Redis as primary store for speed (rejected — violates
  the durability/auditability requirement); event-sourced log as source of truth
  (rejected as unnecessary complexity for this project's scope).
- **Rationale:** Postgres gives durable, queryable, relational storage for the audit
  trail; Redis is used only where its properties (pub/sub, ephemeral cache, fast
  checkpointing) are actually needed, never as the only copy of important data.
- **Consequences:** Every "live" state update path must also have a Postgres write;
  Redis can be flushed at any time without data loss, which should be tested.

## ADR-004: Simulated Production Environment instead of real infrastructure
- **Date:** 2026-08-17
- **Context:** This is not a real production platform; incidents must still look and
  feel realistic to investigate.
- **Alternatives considered:** Standing up real toy services and inducing real failures
  (rejected — real infra cost/complexity for no added investigative realism, given the
  agents only ever see logs/metrics/deploy-event data, not the underlying service).
- **Rationale:** A deterministic, seedable scenario generator produces realistic,
  internally-correlated evidence without needing real infrastructure, and makes
  scenarios reproducible for testing and demos.
- **Consequences:** Scenario generator design quality directly determines how
  convincing and how "investigable" incidents are — this is a real engineering task,
  not a stub.

## ADR-005: Action Planner is deterministic code, not an LLM agent
- **Date:** 2026-08-17
- **Context:** Mapping a verified root cause to a remediation action with a risk level
  is a bounded, rule-shaped decision.
- **Alternatives considered:** LLM-based action planning (rejected — violates the
  "deterministic code over LLM reasoning" principle for exactly this kind of bounded
  decision, and makes risk-level assignment unauditable/non-reproducible).
- **Rationale:** A rule table keyed on root-cause category is simpler, fully testable,
  reproducible, and avoids a safety-relevant decision depending on model sampling.
- **Consequences:** New root-cause categories require a rule-table update, not a prompt
  change — treated as a normal code change with tests.

## ADR-006: Structured Pydantic outputs are mandatory at every agent boundary
- **Date:** 2026-08-17
- **Context:** Raw LLM output must never be trusted application state.
- **Alternatives considered:** Prose output parsed ad hoc downstream (rejected —
  fragile, unauditable, violates the evidence-over-assertions principle).
- **Rationale:** Every agent call target is a Pydantic schema; malformed output is
  retried or rejected, never silently coerced.
- **Consequences:** Slightly more prompt engineering effort per agent up front; much
  higher reliability and testability downstream.

## ADR-007: No autonomous destructive actions — human approval required, simulated execution only
- **Date:** 2026-08-17
- **Context:** Safety requirement from the project brief.
- **Rationale:** Any action above `SAFE` risk requires a persisted `Approval` record
  before it can transition to "executed"; "executed" itself is simulated, not a real
  production action, for the lifetime of this project.
- **Consequences:** No integration with real infrastructure control planes is in scope;
  if this project ever grows real-action capability, that is a new decision requiring
  explicit approval, not an incremental extension of the simulated path.

## ADR-008: pgvector for RAG instead of a standalone vector database
- **Date:** 2026-08-17
- **Context:** RAG is wanted for operational-knowledge (runbook) retrieval, within a
  ₹0 budget and a "don't over-engineer" constraint.
- **Alternatives considered:** Standalone vector DB (Pinecone/Weaviate/etc.) — rejected,
  paid or adds an extra service for no real benefit at this scale.
- **Rationale:** pgvector runs inside the existing Postgres instance, keeping the infra
  footprint minimal while still delivering real retrieval-augmented generation.
- **Consequences:** RAG scope is deliberately kept small (Milestone 17, Phase 2) —
  runbook knowledge only, not a general document store.

## ADR-009: Docker Compose only — no cloud infrastructure
- **Date:** 2026-08-17
- **Context:** ₹0 budget constraint; must be runnable entirely locally.
- **Rationale:** Every service in the stack (Postgres, Redis, backend, frontend,
  observability stack) runs as a Docker Compose service; free-tier LLM API calls are
  the only external dependency.
- **Consequences:** CI (GitHub Actions) must either run against `MockProvider` only, or
  spin up the Compose stack within free CI minutes — this tradeoff is an open decision,
  see "Open Questions" below.

## ADR-010: CI runs against `MockProvider` only; no Docker Compose integration tests in CI initially
- **Date:** 2026-08-17
- **Context:** Resolves open question #1. GitHub Actions minutes and CI runtime are a
  real constraint under the ₹0 budget, and integration tests requiring a live Postgres
  (Milestone 2+) add setup time and flakiness risk to every CI run.
- **Alternatives considered:** Full Docker Compose stack in CI from the start
  (rejected for now — slower, more brittle, not needed to validate agent/orchestration
  logic, which is designed to be testable against mocks per `CLAUDE.md` §10).
- **Rationale:** Unit and orchestration tests against `MockProvider` cover the large
  majority of logic (graph routing, deterministic gates, structured-output validation)
  without any external dependency. Compose-based integration tests remain valuable but
  are not required to gate every commit.
- **Consequences:** Milestone 19 (CI) scopes to lint + type-check + mock-provider test
  suite only. Docker Compose integration tests may be added to CI later as a separate,
  explicitly-scoped change if they prove useful — not implied or scheduled by this
  decision.

## ADR-011: Local sentence-transformers embeddings for pgvector RAG; no paid/hosted embedding API
- **Date:** 2026-08-17
- **Context:** Resolves open question #2. Milestone 17 (RAG) needs an embedding source
  for the runbook knowledge base within the ₹0 budget.
- **Alternatives considered:** Gemini embeddings API (rejected — adds a second
  free-tier rate limit to manage on top of Gemini generation calls, for a component
  that's easy to run fully locally instead).
- **Rationale:** `sentence-transformers` runs entirely locally, has no API cost or rate
  limit, and is sufficient quality for runbook-snippet retrieval at this project's
  scale.
- **Consequences:** Adds a local model-weights download and a heavier Python dependency
  to the backend at Milestone 17 only (not needed before then). No network dependency
  at query time once weights are cached.

## ADR-012: Single-user local demo — no multi-user authentication in the MVP
- **Date:** 2026-08-17
- **Context:** Resolves open question #3. The project brief lists "authentication" and
  "action authorization" as deterministic-code concerns, which raised the question of
  whether a real auth layer is in scope.
- **Alternatives considered:** Minimal login/session auth layer (rejected for MVP —
  adds a full slice of unrelated product surface with no bearing on the agent
  orchestration and evidence-based reasoning this project exists to demonstrate).
- **Rationale:** This is a single-operator local demo. "Action authorization" is still
  implemented as deterministic code (the human-approval gate on risky actions,
  Milestone 12) — it's just not layered under a multi-user login system.
- **Consequences:** No user accounts, sessions, or login UI anywhere in the MVP. If
  multi-user support is ever wanted, it is a new decision and a new milestone, not an
  incremental extension of Milestone 12's approval gate.

## ADR-013: Repository is public
- **Date:** 2026-08-17
- **Context:** Resolves open question #4 — this is a resume-grade project.
- **Rationale:** Public visibility is required for the project to serve its resume
  purpose.
- **Consequences:** No secrets, API keys, or credentials may ever be committed —
  `.env.example` documents required variables with placeholder values only; real
  values stay in a local, gitignored `.env`.

## ADR-014: Frontend work begins after the Phase 1 backend/agent MVP is solid
- **Date:** 2026-08-17
- **Context:** Resolves open question #5.
- **Alternatives considered:** Building the frontend early for incremental visual
  demo-ability (rejected — would pull focus from the harder, more resume-relevant
  agent orchestration and evidence/persistence work during Phase 1, and risks building
  UI against an API surface that's still shifting).
- **Rationale:** `docs/ROADMAP.md`'s existing sequencing (frontend real functionality
  at Milestone 16, after Milestone 13's MVP) already reflected this; this decision
  makes it explicit and settled rather than an open question.
- **Consequences:** Milestone 1's frontend work stays a minimal, non-functional
  skeleton (proves the toolchain runs) — no incremental feature-building on the
  frontend is in scope until Phase 2.

## ADR-015: Evidence-reference relationships are explicit FK-backed join tables
- **Date:** 2026-08-17 (Milestone 2)
- **Context:** `docs/ARCHITECTURE.md` §5 names "evidence refs" on `findings`,
  "supporting/contradicting evidence refs" on `hypotheses`, and "evidence refs" on
  `verification_results`, but doesn't specify how those references are implemented
  relationally. Milestone 2 required a concrete schema.
- **Alternatives considered:** A JSONB array of evidence IDs on each referencing table
  (rejected — no referential integrity, no FK constraints, violates the Milestone 2
  requirement for "primary keys, foreign keys, constraints, indexes... relationships");
  a single polymorphic `evidence_links` table with a `(source_type, source_id)` pair
  (rejected — can't carry a real FK constraint against three different parent tables,
  which is worse for integrity than three small, boring join tables).
- **Rationale:** Three explicit many-to-many join tables — `finding_evidence_links`,
  `hypothesis_evidence_links` (carries a `SUPPORTING`/`CONTRADICTING`
  `relationship_type`), `verification_result_evidence_links` — implement exactly the
  relationships §5 already names, each with real composite-PK FK constraints
  (`ON DELETE CASCADE`). This is standard relational normalization of an
  already-specified relationship, not a new conceptual entity.
- **Consequences:** 3 tables beyond §5's 11-table sketch (14 total). Evidence rows can
  be linked to multiple findings/hypotheses/verification results and vice versa, which
  matches how investigation evidence is actually reused across reasoning steps.

## ADR-016: `runbook_chunks.embedding` is a 384-dimension pgvector column
- **Date:** 2026-08-17 (Milestone 2)
- **Context:** ADR-011 chose local `sentence-transformers` for RAG embeddings but
  didn't pin a specific model/dimension; the `runbook_chunks` table (§5) needed a
  concrete column type at Milestone 2.
- **Rationale:** `all-MiniLM-L6-v2` (384 dimensions) is the standard, small, fast
  default `sentence-transformers` model and needs no GPU — appropriate for a ₹0, purely
  local RAG store. The dimension is fixed in the schema (`pgvector.sqlalchemy.Vector(384)`)
  since pgvector columns are dimension-typed.
- **Consequences:** Milestone 17 (RAG) must use a 384-dim embedding model — if a
  different model is chosen later, it requires a migration to alter the column, not
  just a config change. No ANN index (ivfflat/hnsw) was added on this column yet —
  deferred to Milestone 17 when real data volume and query patterns exist to size one
  correctly; the plain column and extension are sufficient for Milestone 2's
  round-trip/extension-availability tests.

## ADR-017: Backend DB settings default to `localhost`; Docker Compose overrides the backend container explicitly
- **Date:** 2026-08-17 (Milestone 2)
- **Context:** Running `alembic`/`pytest` from the host (`.venv`, no Docker) needs to
  reach Postgres via the port docker-compose.yml publishes to the host; the backend
  *container* needs to reach Postgres via the internal Docker network hostname
  (`postgres:5432`), which is unrelated to whatever host port is published. A real
  conflict surfaced during Milestone 2: this dev machine has a native Windows
  PostgreSQL service already bound to port 5432, so the published host port had to be
  changed via a local `POSTGRES_PORT` override (in `.env`, not committed) — and that
  same variable was being passed straight into the backend container via `env_file`,
  which would have broken its internal connection.
- **Alternatives considered:** Single `POSTGRES_PORT` value used for both host
  publishing and the backend container's connection (rejected — the two are logically
  different values that happen to share a name; conflating them breaks the moment
  either one needs to differ, as it did here).
- **Rationale:** `backend/app/config.py`'s `Settings` defaults to
  `postgres_host="localhost"` with no `.env` auto-load, matching what
  docker-compose.yml publishes to the host for local/test runs.
  `docker-compose.yml`'s `backend` service now sets `POSTGRES_HOST=postgres` and
  `POSTGRES_PORT=5432` directly in its `environment:` block, which overrides whatever
  `env_file: .env` provides — so the container's internal connection is correct
  regardless of what host port `.env`'s `POSTGRES_PORT` publishes.
- **Consequences:** `.env.example`'s `POSTGRES_PORT` comment now documents this split
  explicitly. Anyone hitting a port-5432 conflict on their own machine can change just
  their local `.env`'s `POSTGRES_PORT` (host-side) without touching
  `docker-compose.yml` or breaking the backend container. Documented as a
  troubleshooting scenario in `docs/DEVELOPMENT.md`.

## ADR-018: The Simulated Production Environment is generated in memory, never persisted
- **Date:** 2026-08-17 (Milestone 3)
- **Context:** Milestone 3 needed to decide where generated scenario data (logs,
  metrics, deployment events) lives. `docs/ARCHITECTURE.md` §1 already establishes the
  SPE as "not real infrastructure... the data the agents investigate," and the
  milestone's own instructions were explicit that if the SPE were stored in Postgres
  it must stay clearly separated from incident-investigation state and must not become
  a second application database.
- **Alternatives considered:** Postgres tables for SPE data, either in the same
  database as incident state (rejected outright — the instructions explicitly
  prohibit this) or in a separate schema/database (rejected — adds a real
  infrastructure/migration surface, a second thing to seed and reset, for data that is
  cheap and fast to regenerate deterministically from a seed every time it's needed;
  contradicts "do not introduce a new database system just for simulated data").
- **Rationale:** `NPlusOneScenario` generates all data as plain (frozen) Pydantic
  models held in memory, from a single seeded `random.Random` instance, in a fixed
  generation order. This is the strongest possible separation from incident
  investigation state — not just a different table or schema, but a different system
  entirely, sharing no code path with `app/db/` or `app/repositories/`. "Reset" is
  trivial and always correct: there is no persisted state to clean up, so
  `scenario.reset()` just regenerates from scratch.
- **Consequences:** SPE data does not survive process restart and is never queried via
  SQL — only through the `query_logs`/`query_metrics`/`query_deployments` Python
  interface (`app/spe/base.py`'s `ScenarioEnvironment` protocol), which is exactly the
  boundary future agents (Milestone 6+) will call as tools. If a later milestone needs
  the SPE to be queryable from outside the Python process (e.g., a demo UI showing raw
  "production" data), that requires a new decision — the current design assumes
  in-process use only.

## ADR-019: Retry/backoff lives in agent orchestration, not the LLM provider layer; a fixed 5-type error taxonomy sits between them
- **Date:** 2026-08-17 (Milestone 4)
- **Context:** `docs/ROADMAP.md`'s original Milestone 4 scope line mentioned "retry on
  malformed output" as part of structured-output enforcement. Building it at the
  provider layer was reconsidered during this milestone.
- **Alternatives considered:** Retry loops inside `GeminiProvider.generate_structured`
  itself (e.g., re-prompt on `LLMMalformedResponseError`) — rejected: retry policy
  (how many attempts, backoff, whether to re-prompt with the validation error appended,
  whether a retry budget is shared across a whole agent run) is an orchestration
  concern that needs visibility into the calling agent's context, not something the
  provider can decide in isolation. Building it into the provider now would also mean
  rebuilding or bypassing it once LangGraph orchestration (Milestone 5) exists.
- **Rationale:** `GeminiProvider`/`MockProvider` raise one of 5 fixed
  `LLMProviderError` subtypes (`LLMProviderUnavailableError`,
  `LLMAuthenticationError`, `LLMRateLimitError`, `LLMMalformedResponseError`,
  `LLMProviderFailure` — `app/llm/errors.py`) and do nothing else — no retry, no
  backoff, no swallowing. Callers (future agent/orchestration code) decide what to do
  with each error type: a rate limit might warrant a backoff-and-retry, a malformed
  response might warrant a single re-prompt, an auth failure should probably fail the
  whole run immediately. That decision logic doesn't exist yet and isn't needed until
  Milestone 5+.
- **Consequences:** `docs/ROADMAP.md` Milestone 4's scope line was corrected to
  reflect this. Milestone 5 (LangGraph orchestration skeleton) or later must
  implement whatever retry policy agents need, using this error taxonomy to decide
  per-error-type behavior — not by inspecting provider SDK internals, since none leak
  past `app/llm/`.

## ADR-020: The graph skeleton is stub-only with explicit test-control fields; checkpointing is in-memory, not Redis
- **Date:** 2026-08-17 (Milestone 5)
- **Context:** Milestone 5 builds the LangGraph shape from `docs/ARCHITECTURE.md` §3
  before any real agent exists. Two things needed a concrete decision: how stub nodes
  produce controllable-but-deterministic behavior (success/failure, agreement/
  disagreement) without real intelligence, and what checkpoint mechanism to use given
  §5 lists Redis as a future LangGraph checkpointing backend.
- **Alternatives considered:**
  - Deriving stub success/failure/confidence from something incidental (e.g. hashing
    the incident ID) instead of explicit fields — rejected: makes tests fragile and
    unreadable (a test's intent — "assert the bounded loop stops" — should be visible
    in its setup, not buried in what hash of what UUID happens to produce what
    confidence).
  - Redis-backed checkpointing now, since `docs/ARCHITECTURE.md` §5 mentions it —
    rejected: no Redis client/connection exists anywhere in the codebase yet, and
    Milestone 5's own task scope explicitly says not to add it unless required at
    *this* milestone. Real checkpointing needs matter once a graph run can actually be
    long-lived/interrupted by a real human-approval pause (Milestone 12) or a real
    LLM call (Milestone 6+) — not for a stub graph that completes in milliseconds.
- **Rationale:** `IncidentState` (`app/graph/state.py`) carries two fields that exist
  only for this milestone's testability — `force_branch_failures: list[BranchName]`
  and `force_low_confidence_until_iteration: int` — clearly named and commented as
  test-only controls, not production fields real agents will read or write.
  `app/graph/checkpoint.py`'s `new_checkpointer()` wraps LangGraph's built-in
  `InMemorySaver`, process-local, no new infrastructure.
- **Consequences:** Every routing path (agreement, disagreement-then-resolve,
  disagreement-until-bound, single/partial/total branch failure) is deterministically
  reachable from test setup alone — see `backend/tests/test_graph_*.py`. Checkpointed
  state does not survive a process restart; if/when real agent runs need to survive a
  backend restart or be resumable across a real human-approval wait, that requires a
  new decision (likely Redis or Postgres-backed checkpointing) at the milestone that
  actually needs it, not now. The two test-control fields must not be read by any
  future real agent implementation — they exist solely to make this skeleton's control
  flow exercisable.

## ADR-021: An agent's structured LLM output is persisted as a `ToolCall`, not a new column or table
- **Date:** 2026-08-17 (Milestone 6)
- **Context:** Milestone 6 needed to persist the Triage Agent's structured result and
  execution metadata (model name, token usage) somewhere. `agent_executions`
  (Milestone 2) has only lifecycle columns — `id`, `incident_id`, `agent_name`,
  `status`, `started_at`, `finished_at`, `error_message`, `created_at` — no column for
  a structured result, a model/provider name, or usage metadata. This is the "if
  storing the structured result requires a schema decision, stop and document it"
  case the milestone's task called out explicitly.
- **Alternatives considered:**
  - Add `model`, `usage`, and a `result` JSONB column directly to `agent_executions` —
    rejected: this milestone's own scope explicitly says "do not redesign the
    database," and a migration wasn't necessary once the alternative below was
    considered — see Rationale.
  - A new table (e.g. `agent_results`) dedicated to structured agent output — rejected
    for the same reason, and for being genuinely unnecessary: an equally appropriate
    existing structured-persistence boundary already exists (below).
- **Rationale:** `tool_calls` (Milestone 2) already has exactly the right shape —
  `agent_execution_id`, `tool_name`, `input` (JSONB), `output` (JSONB),
  `duration_ms` — for "an agent invoked something bounded and got structured data
  back." An LLM call fits that shape: `run_triage`
  (`backend/app/agents/triage.py`) persists it as a `ToolCall` with
  `tool_name="llm.generate_structured"`, `input` containing the prompt version and
  raw trigger, and `output` containing `{"result": <TriageResult as JSON>, "model":
  ..., "usage": {...}}`. This is a genuine (if broader-than-originally-envisioned)
  reuse of an existing boundary, not an invented one: `docs/ARCHITECTURE.md`'s
  original `tool_calls` description ("investigation agents call into the SPE's
  internal tool API") only anticipated SPE queries as "tools"; this decision extends
  that concept to "any bounded external call an agent makes," which an LLM call
  clearly is. No migration, no schema change.
- **Consequences:** `agent_executions` itself remains lifecycle-only — to find what an
  agent actually produced, join to its `tool_calls`. Every future real agent
  (Milestone 7+) that calls an `LLMProvider` should follow the same pattern
  (`tool_name` describing the call, `output` carrying `result`/`model`/`usage`) for
  consistency, rather than each inventing its own ad hoc persistence shape. If a
  future milestone finds it needs to *query* agent results directly (not just via a
  join) at real scale, that is a new decision, not an incremental extension of this
  one.

## ADR-022: Evidence citation uses agent-controlled labels, validated server-side -- never LLM-provided UUIDs
- **Date:** 2026-08-17 (Milestone 7)
- **Context:** The three investigation agents need to link their `Finding` to the
  specific `Evidence` rows that support it (`finding_evidence_links`, §5). The LLM
  can't know a real `Evidence` UUID in advance (evidence is persisted *before* the LLM
  call, but its IDs are never shown to the model) -- something has to bridge "what the
  model says it used" and "what's actually in the database," without ever trusting
  the model to produce a real, valid identifier.
- **Alternatives considered:**
  - Link *all* retrieved evidence to the finding unconditionally, with no citation
    step -- rejected: doesn't let a finding indicate *which* evidence specifically
    supports it (a log agent might retrieve 20 entries but only 3 are actually
    relevant), and doesn't exercise or prove out any "don't trust the model" defense
    at all.
  - Show the model real `Evidence` UUIDs and ask it to echo them back -- rejected:
    trains/invites exactly the failure mode CLAUDE.md's evidence-over-assertions
    principle and this milestone's "do not fabricate... citations" requirement warn
    against -- a model that hallucinates a syntactically-valid-looking UUID would
    silently create a link to the *wrong* evidence, or crash on a foreign-key
    violation for a nonexistent one, with no defense against either.
- **Rationale:** Each agent (`app/agents/{logs,metrics,deployment}_investigation.py`)
  assigns short labels ("E1", "E2", ...) to the evidence it shows the model in the
  prompt, keeps its own label→UUID mapping, and asks the model to cite labels in
  `FindingContent.evidence_refs`. After the response comes back, only labels that
  exist in the agent's own mapping are turned into `finding_evidence_links` rows --
  any label the model invents (or a citation of something never shown to it) is
  silently dropped, never linked, never raises. See
  `backend/tests/test_*_investigation_agent.py::test_no_fabricated_evidence_is_accepted_for_invalid_citations`.
- **Consequences:** A finding's linked evidence is always a subset of what was
  actually retrieved from the real SPE for that call -- 100% traceable, 0% fabricable,
  by construction rather than by hoping the model behaves. `Finding`/`FindingContent`
  (`app/agents/finding.py`) are shared across all three investigation agents (their
  output shape is identical) with `source` filled in by the agent itself, not asked of
  the model -- the model can't misreport its own agent's identity because it's never
  asked to.

## ADR-023: One scenario instance per graph build; incident-to-scenario mapping is out of scope
- **Date:** 2026-08-17 (Milestone 7)
- **Context:** Investigation agents need a `ScenarioEnvironment` (§8) to query. All
  three branches investigating the *same* incident must query the *same* scenario
  instance (otherwise "logs" and "metrics" could end up reasoning about two different
  fake incidents). `build_graph`/`run_incident_workflow` needed a concrete way to
  supply one.
- **Alternatives considered:** Deriving which scenario/seed to use from the incident's
  `raw_trigger` or some other per-incident field -- rejected for now: nothing in the
  architecture yet maps an `Incident` row to "which SPE scenario generated the data
  it's supposedly about." Only one scenario (`NPlusOneScenario`) exists (Milestone 3);
  designing a mapping mechanism for a hypothetical second scenario now would be
  speculative.
- **Rationale:** `build_graph(scenario=...)` accepts a `ScenarioEnvironment`, closed
  over identically by all three investigation node factories, defaulting to a fresh
  default-seed `NPlusOneScenario()` if not supplied -- mirroring the existing
  `llm_provider` parameter's pattern exactly (`ADR` precedent: Milestone 4/6).
- **Consequences:** Every incident investigated through one `build_graph()` call
  queries the same scenario instance, which is correct for this project's demo
  purposes (one scenario is active "in production" at a time) but does not yet support
  "incident A is about scenario X, incident B is about scenario Y" in a single running
  system. If/when Milestone 14 (remaining scenarios) needs that, mapping an incident to
  its scenario is a new decision, not an incremental extension of this one.

## ADR-024: RCA's authoritative confidence is derived deterministically in app code, never trusted from the LLM directly
- **Date:** 2026-08-17 (Milestone 8)
- **Context:** `RCAResultContent` (the LLM's structured output, `app/agents/rca.py`)
  includes both per-hypothesis `confidence` values and its own separate, self-reported
  `overall_confidence` field. CLAUDE.md §5 requires "deterministic code over LLM
  reasoning" wherever application code can validate or compute something reliably
  itself, and this milestone's task explicitly said not to "blindly trust the LLM's
  confidence" and to perform any deterministic validation "outside the LLM" -- without
  building an elaborate mathematical confidence model.
- **Alternatives considered:**
  - Trust `RCAResultContent.overall_confidence` directly as `IncidentState.overall_confidence`
    (what feeds `disagreement_gate_node`'s threshold check) -- rejected: nothing stops
    this self-reported number from being inconsistent with the hypotheses it
    accompanies (e.g. a model could report `overall_confidence=0.9` while every
    individual hypothesis it returned is 0.1), and there is no way for application
    code to detect or correct that if the raw value is trusted outright.
  - Build a weighted/statistical aggregate confidence model (e.g. combining hypothesis
    confidences, evidence counts, and source diversity into one score) -- rejected:
    explicitly out of scope for this milestone ("do not build a complicated
    mathematical confidence model") and not something the current evidence justifies
    the complexity of yet.
- **Rationale:** `run_rca_analysis` derives the actual, authoritative
  `overall_confidence` as `max()` of the *persisted* hypotheses' own confidences --
  each of which has itself already been through one deterministic guard: a hypothesis
  the model cites with zero valid (server-side-validated, ADR-022-style) supporting
  evidence has its confidence clamped to `MAX_CONFIDENCE_WITHOUT_SUPPORTING_EVIDENCE`
  (0.2), regardless of what the model itself claimed. The model's own
  `RCAResultContent.overall_confidence` and `disagreement` fields are still generated
  (satisfying this milestone's schema requirements) and persisted in the `ToolCall`
  audit trail for inspectability, but neither is ever propagated into
  `IncidentState`/routing as authoritative -- `disagreement_gate_node` itself is
  completely unchanged from Milestone 5/7 and never reads either field.
- **Consequences:** The disagreement gate's behavior remains exactly as
  simple/deterministic/unit-testable as before (`docs/ROADMAP.md` Milestone 9's own
  acceptance criteria) -- RCA becoming real did not require touching it. A hypothesis
  can never look "strongly supported" in persisted state purely because the model
  asserted a high number; it has to actually cite real, validated evidence. This is a
  narrow, explainable rule (one `min()` clamp, one `max()` reduction), not a
  confidence-modeling system -- if a more sophisticated aggregate confidence approach
  is ever needed, it is a new decision, not a quiet extension of this one.

## ADR-025: Verification's 3-state status and supporting/contradicting evidence distinction live at the application layer, not the database schema
- **Date:** 2026-08-18 (Milestone 10)
- **Context:** Milestone 10 required a `VerificationResult` with an explicit bounded
  status enum (CONFIRMED / REJECTED / INCONCLUSIVE) and separate
  `supporting_evidence`/`contradicting_evidence` fields. Two mismatches with the
  existing §5 schema (Milestone 2) surfaced:
  1. `app.db.models.VerificationOutcome` (the persisted `verification_results.outcome`
     Postgres enum) has only two values, `CONFIRMED`/`REFUTED` -- there is no
     persisted slot for a genuinely distinct "we could not determine this" state.
  2. `verification_result_evidence_links` (unlike `hypothesis_evidence_links`) has no
     `relationship_type` column -- it is a flat "this evidence was involved" link,
     with no supporting-vs-contradicting distinction at the DB level.
- **Alternatives considered:**
  - Add an Alembic migration: `ALTER TYPE verification_outcome ADD VALUE
    'INCONCLUSIVE'`, and add a `relationship_type` column to
    `verification_result_evidence_links` mirroring `hypothesis_evidence_links` --
    rejected: this milestone's own instructions were unusually explicit and repeated
    on this exact point ("do not add database tables unless the current schema
    genuinely cannot support the requirement," "do not redesign the database," "use
    the existing repository/schema"). The existing schema is not *incapable* of
    representing verification outcomes -- `REFUTED` already means "not confirmed,"
    which is true of both REJECTED and INCONCLUSIVE at the coarse level the database
    actually needs for `Hypothesis.status`-adjacent bookkeeping; only the *richer*
    domain-level distinction the milestone asked for has nowhere to live in the
    current columns.
  - Silently collapse the domain model to the DB's 2-state shape everywhere (drop
    `INCONCLUSIVE` and the supporting/contradicting split from the Pydantic types
    too) -- rejected: this would fail the milestone's explicit schema requirement
    outright, and would remove real, useful structure (the distinction between "we
    actively found this wrong" and "we don't know" matters to a human reading a
    verification result, and to a later Action Planner deciding whether to escalate).
- **Rationale:** `app.agents.verification.VerificationStatus` (CONFIRMED / REJECTED /
  INCONCLUSIVE) and `VerificationResult.supporting_evidence_ids`/
  `contradicting_evidence_ids` are the full-fidelity domain types --
  `IncidentState.verification_result` holds one directly, and the complete structured
  LLM response (including which labels were cited as supporting vs. contradicting) is
  persisted in the `ToolCall` audit trail (`tool_name="llm.generate_structured"`,
  ADR-021's existing boundary). Only the *persisted* `verification_results` row uses
  the coarser existing shape: `REJECTED` and `INCONCLUSIVE` both map to
  `VerificationOutcome.REFUTED` (both are, at the database's level of granularity,
  "not confirmed"), and `verification_result_evidence_links` links the union of
  supporting and contradicting evidence IDs as one flat set (mirroring how
  `HypothesisRepository.add_verification_result`'s existing signature already only
  accepts one undifferentiated `evidence_ids` sequence). A verification pass with no
  viable hypothesis at all (`hypothesis_id=None`) persists no `verification_results`
  row -- the FK is `NOT NULL`, and there being nothing to attach a row to is itself
  the correct, self-explanatory outcome, not a gap.
- **Consequences:** Zero schema changes, zero new tables, zero migrations for this
  milestone -- fully compliant with its explicit instructions. The full 3-state,
  supporting-vs-contradicting-aware result is available everywhere application code
  and tests actually consume `VerificationResult` (graph state, the returned
  `VerificationOutcome`, the audit trail); only a direct SQL query against
  `verification_results.outcome` or `verification_result_evidence_links` would see
  the coarser, collapsed shape. If a future milestone needs to query "was this
  specifically REJECTED vs. INCONCLUSIVE" or "was this evidence specifically
  contradicting" directly from SQL (rather than from the JSONB audit trail), that is
  a new, deliberate schema decision -- not an incremental extension of this one.

## ADR-026: Action Planner uses LLMProvider for reasoning (documented exception to CLAUDE.md §4's default), and RecommendedAction gained four new columns
- **Date:** 2026-08-18 (Milestone 11)
- **Context:** CLAUDE.md §4 states: "The Action Planner is a deterministic service,
  not an LLM agent, unless a specific, documented reason emerges to change that."
  `docs/ROADMAP.md`'s original Milestone 11 text matched this ("deterministic rule
  table," "no LLM call in this component"). This milestone's actual task instructions
  explicitly directed the opposite: "Use LLMProvider for structured reasoning, but
  enforce deterministic safety rules in application code" -- an explicit user
  instruction is precisely the trigger CLAUDE.md's "unless" clause anticipates. This
  ADR is that documented reason, per CLAUDE.md's own requirement to record such a
  deviation.

  Separately, the requested `RecommendedAction` shape (action, rationale, risk level,
  expected impact, rollback plan, `requires_human_approval`, confidence) has four
  fields (`expected_impact`, `rollback_plan`, `requires_human_approval`, `confidence`)
  with no existing column to hold them -- unlike Milestone 10's `VerificationResult`
  situation (ADR-025), where the existing columns were merely *coarser* than the
  domain model and could absorb it losslessly, here there is genuinely nowhere for
  this data to live at all.
- **Alternatives considered:**
  - Keep the Action Planner fully deterministic (a rule table, per the original
    roadmap text), ignoring this milestone's explicit instruction -- rejected: the
    instruction is unambiguous and is exactly the documented-exception case CLAUDE.md
    itself describes, not a casual scope-creep request.
  - Push `expected_impact`/`rollback_plan`/`requires_human_approval`/`confidence`
    into the existing `rationale` text field (à la ADR-025's approach for
    verification) instead of adding columns -- rejected here specifically because,
    unlike ADR-025's fields, `requires_human_approval` is not an audit-trail nuance;
    it is a field Milestone 12 (Human Approval Workflow) will need to query directly
    ("which actions are pending approval") to gate real behavior, not just to inspect
    after the fact. Burying it in free text would make that milestone materially
    harder for no benefit, and the milestone's own instructions permit this
    ("do not add new *tables* unless genuinely required" -- columns on an existing
    table are a different, much smaller kind of change, not addressed by that
    restriction).
- **Rationale:** `app/agents/action_planner.py` calls `LLMProvider.generate_structured`
  only when verification actually `CONFIRMED` a hypothesis (never on REJECTED/
  INCONCLUSIVE/no-hypothesis-at-all, which escalate deterministically with zero LLM
  calls -- structurally enforcing "unverified hypotheses cannot produce a confident
  remediation recommendation" and "failed verification cannot produce a successful
  remediation state," not by hoping the model declines). The model has no
  `requires_human_approval` or `confirmed`-style field to report at all; application
  code derives `requires_human_approval` purely from `risk_level` (`!= SAFE`,
  matching `docs/ROADMAP.md` Milestone 12's own planned design of "gating any action
  above SAFE risk" -- a strict superset of "high-risk actions require approval") and
  caps the persisted `confidence` at `min(model_confidence, verification_confidence)`
  -- a remediation can never look more certain than the diagnosis it rests on. A new
  Alembic migration (`defa7817b599`) adds `expected_impact`/`rollback_plan` (`Text`,
  `NOT NULL`), `requires_human_approval` (`Boolean`, `NOT NULL`), and `confidence`
  (`Numeric(3,2)`, `NOT NULL`, `0<=x<=1` check, matching `findings`/`hypotheses`'
  existing confidence-column convention) to `recommended_actions`, plus a new
  `AgentName.ACTION_PLANNING` enum value (additive -- Postgres has no `DROP VALUE`,
  so the migration's `downgrade()` intentionally leaves it in place rather than
  faking reversibility). No new tables.
- **Consequences:** The Action Planner is now real and LLM-backed, matching every
  other agent's "LLM reasons, application code enforces safety" pattern in this
  codebase, with `run_action_planning` independently unit-testable exactly like
  every other agent (`docs/ROADMAP.md`'s original "unit tests cover the rule table
  directly" intent is preserved -- the *deterministic safety rules* are what's
  directly unit-tested, not a full rule table, since there no longer is one).
  `recommended_actions` now has real, structured, queryable columns Milestone 12 can
  build on directly. If a future milestone decides the Action Planner should revert
  to fully deterministic, that is itself a new decision to record, not an implicit
  reversal of this one.

## ADR-027: Human Approval is a deterministic service in its own `app/services/`
package (not an agent), `Approval` gained one new column, and one-decision-per-action
is enforced in application code, not the schema
- **Date:** 2026-08-18 (Milestone 12)
- **Context:** Milestone 12's task instructions were explicit and repeated: the human
  approval workflow "must be a deterministic application service" that "makes ZERO LLM
  calls" -- unlike Milestone 11's Action Planner (ADR-026), there is no documented
  exception here; CLAUDE.md §4's fixed agent roster (6 agents + the Action Planner
  exception) was never meant to include a 7th/8th entry for approval, and this
  milestone's instructions confirm that reading directly. Three concrete design
  questions followed from that: (1) where should the service's code live, given every
  existing per-stage module is `app/agents/<name>.py`; (2) does `Approval` need a
  schema change; (3) how should "an action can only be decided once" be enforced, given
  `approvals.action_id` has only a non-unique index.
- **Alternatives considered:**
  - Put the service in `app/agents/approval.py`, matching every other stage's file
    location -- rejected: `app/agents/` is reserved for LLM-backed reasoning modules in
    this codebase (every existing file there calls `LLMProvider`); placing a
    zero-LLM-call module there would visually contradict CLAUDE.md §4's explicit "this
    is not one of the 6 agents, and not the Action Planner exception either" framing,
    for a project whose whole differentiator is disciplined agent-boundary reasoning.
  - Inline the logic directly in `app.graph.nodes.human_approval_node`, the way
    `disagreement_gate_node` is inline -- rejected: unlike the gate (a permanent,
    graph-topology-only decision -- ADR-020), this milestone's own instructions require
    a separately callable, independently unit-testable function the node merely calls,
    the same shape every other real node already has (a dedicated module + a thin
    `make_<x>_node` factory). Inlining it would also violate the instruction that "the
    graph node must not directly manipulate SQLAlchemy models."
  - Add a unique constraint on `approvals.action_id` so "one decision per action" is
    also enforced at the database level -- rejected for this milestone: the existing
    schema already has only a non-unique index (no prior milestone added uniqueness
    here), this is a single-operator local demo with no concurrent-approval race to
    guard against, and the milestone's own instructions frame idempotency as "enforce
    through application logic and the existing unique constraints" -- conditional on
    constraints that already exist, which none do here. Application-level idempotency
    (`submit_approval_decision` checks for an existing `Approval` row before creating
    one, and returns it unchanged on any later call) is sufficient and adds no schema
    risk. This can be revisited if the system ever gains concurrent/multi-actor access.
- **Rationale:** `app/services/approval_service.py` holds `ApprovalDecisionRequest`
  (the human's input -- decision + optional rejection reason + approver, all bounded/
  typed, never free-form) and `submit_approval_decision`, which loads the
  `RecommendedAction` via the existing `ActionRepository`, verifies it belongs to the
  incident, short-circuits to the existing decision if one is already persisted
  (immutable -- a second call, whether it repeats or contradicts the first, never
  creates a second row or overwrites the first), verifies verification actually
  `CONFIRMED` a hypothesis, and only then requires an explicit `ApprovalDecisionRequest`
  to persist a new `Approval` -- no decision ever defaults to APPROVED. It never
  executes the recommended action; no execution tool exists anywhere in this codebase
  for it to call (CLAUDE.md §5). `Approval` gained one nullable column,
  `rejection_reason` (migration `e39461b36ee7`) -- genuinely nowhere to live in the
  existing columns, unlike ADR-025's situation where the existing enum was merely
  coarser than what was needed. No new tables, no new enum values, no
  `AgentExecution`/`AgentName` entry for approval (unlike every real agent) --
  consistent with it not being an agent at all; the persisted `Approval` row alone
  already answers every auditability question this milestone requires (which incident,
  which action, what decision, when, why if rejected).
- **Consequences:** `app/services/` now exists as a second top-level package alongside
  `app/agents/`, visually encoding "deterministic, no LLM" the way `app/agents/`
  encodes "LLM-backed" -- a precedent future non-agent workflow steps (if any) should
  follow rather than each inventing their own placement. `app.graph.nodes.
  make_human_approval_node` follows the exact same factory-closes-over-infrastructure
  shape as every other real node, except it only needs a session factory, no
  `LLMProvider` -- the first real node in this codebase to demonstrate that shape
  without an LLM dependency. `IncidentState.approval_status` (pre-existing) is real now
  instead of an auto-APPROVED stub value; `approval_id`/`approval_timestamp`/
  `rejection_reason`/`approval_error`/`approval_decision_request` are new fields
  following the codebase's established `<stage>_error` and typed-input-embedded-in-
  state conventions. If a future milestone adds concurrent/multi-actor approval access,
  revisiting the "no DB-level uniqueness" choice above is that milestone's own decision
  to make, not an implicit gap in this one.

## ADR-028: Final Report is LLM-backed for narrative prose only -- the persisted
structured record is built entirely by application code, never read back from the model
- **Date:** 2026-08-18 (Milestone 13)
- **Context:** `docs/ROADMAP.md`'s Milestone 13 objective has always read "LLM-assisted
  natural-language report layered over already-persisted structured state" -- unlike
  the Action Planner (ADR-026), this is not an override of an earlier deterministic
  plan; CLAUDE.md §5 separately lists "natural-language report generation" among the
  explicitly allowed LLM uses. The acceptance criteria require the report to answer ten
  specific questions (what/when/which service/evidence/hypotheses considered/why
  preferred/contradicting evidence/confidence/recommended action/why safe-or-risky)
  "traceably from persisted data" -- i.e. auditable, not just readable.
- **Alternatives considered:**
  - Ask the LLM to generate the entire report, including a structured summary object,
    the way Triage/RCA/Verification/Action Planner ask the model for their primary
    domain object -- rejected: by report time, every judgment call (severity,
    hypotheses, confirmation, remediation, risk) has already been made and persisted by
    an earlier stage. There is no new judgment call left for the report to make, only
    synthesis -- asking the model to also *reconstruct* the structured facts (rather
    than just narrate them) would be strictly worse for traceability than reading them
    straight from `IncidentState`, and would reopen exactly the "trust the LLM's
    self-report" risk CLAUDE.md §5 exists to avoid.
  - Make the report fully deterministic (a template string built from `IncidentState`,
    no LLM call at all) -- rejected: this is precisely what Milestone 13's own
    objective (LLM-assisted narrative) and CLAUDE.md §5's explicit allowance both call
    for; a template would satisfy "traceable" but not "natural-language."
  - Persist a partial/best-effort `IncidentReport` row when the report agent's own LLM
    call fails, using a fallback narrative -- rejected in favor of matching every other
    real node's existing convention exactly: an in-memory-only fallback result
    (`report_id=None`) with `final_report_error` set, no DB write on that path, same as
    `triage_error`/`rca_error`/`verification_error`/`action_planning_error`'s
    established outer-safety-net shape (`app.graph.nodes`).
- **Rationale:** `app/agents/report.py`'s `ReportContent` (the LLM's only output) has
  exactly one field, `narrative: str` -- no other field exists for the model to fill.
  `build_structured_summary` (pure, deterministic, independently unit-tested) builds
  the entire persisted `IncidentReport.structured_summary` (JSONB) directly from the
  same already-validated `IncidentState` inputs the prompt is built from, and nothing
  in it is ever read from `response.data`. This is ADR-024's "deterministic code over
  LLM reasoning" pattern (applied there to RCA confidence) taken to its limit: even an
  imperfect or oddly-phrased narrative can never corrupt the audited record, because
  the record never reads anything back from the model at all. The terminal-
  investigation-failure path (all branches failed) never calls the LLM either -- same
  reasoning as `action_planner._escalate_without_calling_the_model`: there is no
  finding, hypothesis, or verification for a model to reason about, so
  `_terminal_failure_report` deterministically persists a real `IncidentReport`
  explaining the failure instead. `IncidentReport` (narrative `Text`, `structured_summary`
  `JSONB`, Milestone 2) already had everything needed -- no new columns, no new tables.
  One new `AgentName.REPORT_GENERATION` enum value was added (migration `cdfd0ba5d16a`,
  additive, same one-way-`ADD VALUE` precedent as `defa7817b599`/ACTION_PLANNING) so the
  report agent can persist a real `AgentExecution`/`ToolCall` audit trail exactly like
  every other real LLM-backed agent -- including on the terminal-failure path, which
  now touches the database where the old stub never did (two pre-existing tests were
  updated to use a real, committed `Incident` row for this reason).
- **Consequences:** The graph's final node is now real; every one of the 12 nodes is.
  `IncidentState.final_report` changed type from the placeholder `ReportStub` (`summary:
  str`) to the real `IncidentReportResult` (`report_id`, `incident_id`, `narrative`,
  `structured_summary`, `generated_at`) -- `report_id`/`generated_at` are `None` only on
  the rare in-memory-only LLM-failure fallback, never on a real persisted row. Three
  pre-existing tests needed their `.summary` attribute access updated to `.narrative`
  (and, for the two agreement-path tests, their `agent_execution_ids` count updated
  6->7->8 the same way Milestone 11 needed it 6->7) -- expected, not scope creep, given
  the milestone's own explicit instruction to replace the stub. A real end-to-end Gemini
  run (post investigation-agent-telemetry-fix) confirmed the full 12-node graph produces
  a real, traceable `IncidentReport` row against real API responses, with complete
  token-usage totals for the first time (see `docs/SESSION_LOG.md`).
