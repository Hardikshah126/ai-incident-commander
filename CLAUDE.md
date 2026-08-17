# CLAUDE.md — AI Incident Commander

Permanent project instructions for any Claude Code session working in this repository.
This file is the source of truth for engineering rules. `docs/` contains the current
architecture, roadmap, decision history, dev instructions, and session log — read them
too, per the Session Start Protocol below.

---

## 1. What this project is

**AI Incident Commander** is a multi-agent production incident investigation and
root-cause analysis system. It is a resume-grade demonstration of real AI systems
engineering: structured multi-agent orchestration, evidence-based reasoning, persistent
auditable state, and human-in-the-loop safety — not a chatbot and not a superficial
"agents talking to agents" demo.

The system receives a simulated production incident and coordinates specialized agents
to investigate logs, metrics, deployments, and operational knowledge; produce competing
root-cause hypotheses; detect disagreement or insufficient evidence; verify the
strongest hypothesis; and generate a risk-aware, human-approved remediation
recommendation — with a full, replayable audit trail.

Full detail: `docs/ARCHITECTURE.md` (design), `docs/ROADMAP.md` (plan), `docs/DECISIONS.md`
(why things are the way they are).

---

## 2. Cost constraint — non-negotiable

This is a **₹0 resume project**.

- No paid infrastructure, managed databases, paid Redis, paid observability platforms,
  cloud infrastructure, or paid APIs — ever — without explicit user approval first.
- Free-tier APIs only, and only where unavoidable (Gemini).
- Everything must run locally via Docker Compose.
- Every code path that calls an LLM must be swappable for a deterministic mock, so the
  test suite never needs a live API key or network access.

If a task seems to require paid infrastructure, stop and ask — do not substitute a paid
alternative silently.

---

## 3. Technology stack (target)

| Layer | Choice |
|---|---|
| Backend | Python, FastAPI, Pydantic, SQLAlchemy, PostgreSQL |
| Agentic AI | LangGraph, Gemini (behind a provider abstraction) |
| State / infra | Redis (transient/pubsub/cache), PostgreSQL (durable), pgvector (RAG) |
| Observability | OpenTelemetry, Prometheus, Loki, Grafana |
| Frontend | Next.js, TypeScript, Tailwind CSS, shadcn/ui, WebSockets |
| Dev | Docker Compose, Pytest, GitHub Actions |

Do not introduce alternatives to these (a different ORM, a different orchestration
framework, a different frontend stack, etc.) without recording the change as a decision
in `docs/DECISIONS.md` and getting explicit approval — see §8.

---

## 4. Agents — fixed roster, do not expand casually

1. Incident Triage Agent
2. Logs Investigation Agent
3. Metrics Investigation Agent
4. Deployment Investigation Agent
5. Root Cause Analysis Agent
6. Verification Agent

The **Action Planner** is a deterministic service, not an LLM agent, unless a specific,
documented reason emerges to change that.

Agent count exists for *specialization and controlled reasoning*, not for show. Do not
add a new agent because a task feels agent-shaped — prefer extending an existing agent
or adding deterministic code first.

---

## 5. Core engineering principles

These are load-bearing and apply to every session, not just the first one.

**Evidence over assertions.** Agents never return bare conclusions like "likely database
issue." Every finding is a structured object with: finding, evidence, evidence source,
confidence, reasoning summary, timestamp, and agent execution ID. Raw LLM output is
never trusted application state — it is parsed into a validated structure or rejected.

**Structured outputs everywhere.** Every agent boundary uses Pydantic models. No parsing
of arbitrary prose to extract application-critical data.

**Deterministic code over LLM reasoning.** Never use an LLM for something plain code can
do reliably: threshold calculations, state transitions, permissions, validation,
database writes, authentication, action authorization. Use LLMs only for: hypothesis
generation, evidence interpretation, investigation planning, ambiguous classification,
cross-source reasoning, and natural-language report generation. When in doubt, push the
decision into deterministic code and let the LLM produce inputs to that decision, not
the decision itself.

**Human-in-the-loop safety.** Agents may recommend actions. Agents must never
independently execute a potentially destructive action. Any such action requires
explicit human approval, recorded as its own auditable entity. The initial project uses
simulated remediation, not real production actions.

**Agent disagreement is a first-class case.** The orchestrator must not resolve
conflicting findings by simply picking the highest confidence score. It must be able to
detect disagreement or insufficient evidence and route back into further investigation
before proceeding to verification.

**Persistent state.** Anything that matters must survive a process restart: incidents,
agent executions, tool calls, findings, evidence, hypotheses, verification results,
recommended actions, approval decisions. PostgreSQL is the source of truth. Redis is for
transient state, caching, and pub/sub — never the sole store of anything durable.

**Auditability.** Every investigation must be replayable end-to-end from persisted
state. If a piece of information would be needed to answer "why did the system conclude
this," it gets persisted.

---

## 6. Anti-scope-creep guardrails

Do **not** introduce, even as a "quick win":

- Kubernetes, Kafka, Terraform, real production deployment automation
- Autonomous production remediation (real, non-simulated destructive actions)
- Additional cloud infrastructure beyond what's listed in §3
- New agents beyond the roster in §4 without a recorded decision
- Abstractions, config flags, or "future-proofing" for requirements nobody has asked for
- Refactors of unrelated code while implementing a feature
- Comments explaining *what* code does; only *why*, and only when non-obvious

If the spec and "don't over-engineer" pull in different directions, prefer the smaller
implementation and note the tradeoff in `docs/DECISIONS.md` rather than silently
gold-plating or silently cutting scope.

---

## 7. Session Start Protocol

At the start of every session:

1. Read this file (`CLAUDE.md`).
2. Read `docs/ROADMAP.md`.
3. Read `docs/SESSION_LOG.md`.
4. Read `docs/ARCHITECTURE.md` if the task touches architecture-sensitive code.
5. Run `git status`.
6. Run `git log --oneline -10` (or similar) to see recent commits.
7. Identify the current milestone from the roadmap.
8. Identify the exact next task from the last `SESSION_LOG.md` entry's "Exact next step."
9. Give the user a brief summary of current state before doing anything else.
10. Only ask for confirmation if a major architectural decision is required to proceed —
    otherwise, proceed with the identified next task.

Do not repeat completed work. Do not start a new feature because it looks interesting.
Follow the roadmap.

---

## 8. Change Control

Before implementing anything non-trivial:

1. Identify the relevant roadmap milestone in `docs/ROADMAP.md`.
2. Inspect the existing implementation relevant to it.
3. State the minimal implementation plan in the conversation.
4. Implement only that scope.
5. Run tests.
6. Review the diff.
7. Update documentation (see §9).
8. Stop.

Do not combine unrelated milestones into a single change. Do not implement Milestone
N+1 work while doing Milestone N, even if it's "right there."

Any deviation from the stack in §3, the agent roster in §4, or an existing recorded
decision in `docs/DECISIONS.md` requires explicit user approval **before**
implementation, and must be recorded as a new decision afterward.

---

## 9. Session End Protocol

At the end of every meaningful coding session:

1. Run relevant tests.
2. Inspect `git diff` (and `git status`).
3. Confirm actual implementation status — do not round up.
4. Update `docs/SESSION_LOG.md` with a new entry (see template in that file).
5. Update `docs/ROADMAP.md` milestone statuses to match reality.
6. Update `docs/ARCHITECTURE.md` only if the architecture actually changed.
7. Update `docs/DECISIONS.md` only if a meaningful architectural decision was made.
8. Update `docs/DEVELOPMENT.md` if setup/run/test instructions changed.
9. Report to the user: what was completed, what remains, test results, known issues,
   and the exact next task.

**Never claim work is complete if tests are failing.** Never silently mark a roadmap
item complete. If something is partially done, say so explicitly and mark it
`IN_PROGRESS` or `BLOCKED`, not `COMPLETE`.

---

## 10. Testing philosophy

- Every code path that calls an LLM must accept an injected provider, so tests run
  against a deterministic mock implementing the same interface.
- Deterministic code (state transitions, thresholds, permissions, aggregation,
  approval gating) gets real unit tests with real assertions — not "it didn't throw."
- Agent orchestration (LangGraph graph shape, routing, disagreement handling) is tested
  with mocked agent outputs so graph logic is verified independently of LLM behavior.
- Integration tests exercise the real Postgres/Redis via Docker Compose, not mocks —
  mocking the database is not acceptable for anything that touches persistence
  correctness.

---

## 11. Documentation map

| File | Purpose |
|---|---|
| `CLAUDE.md` | This file — permanent rules |
| `docs/ARCHITECTURE.md` | Current architecture, components, data flow, agent graph, infra, boundaries |
| `docs/ROADMAP.md` | Milestones with status, scope, dependencies, acceptance criteria |
| `docs/DECISIONS.md` | ADR-style record of architectural decisions |
| `docs/DEVELOPMENT.md` | How to run, test, configure, and troubleshoot locally |
| `docs/SESSION_LOG.md` | Chronological session log — always ends with "Exact next step" |
