"""Logs Investigation Agent -- interprets retrieved log evidence for a
service/time window. Does NOT diagnose a root cause (see
app.agents.finding.Finding's docstring).
"""

import time
import uuid

from app.agents.finding import Finding, FindingContent, InvestigationOutcome
from app.agents.triage import TriageResult
from app.db.models import AgentName
from app.llm.base import LLMProvider
from app.llm.errors import LLMProviderError
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.finding_repository import FindingRepository
from app.spe.base import ScenarioEnvironment
from app.spe.models import LogEntry
from app.tools.spe_tools import query_logs

LOGS_PROMPT_VERSION = "logs-v1"
LOGS_QUERY_LIMIT = 20

LOGS_SYSTEM_PROMPT = f"""\
You are the Logs Investigation agent for an automated incident-investigation system \
(prompt version: {LOGS_PROMPT_VERSION}).

Your job is to interpret the log entries listed below and report observations. You do \
NOT diagnose a root cause -- that happens later, only after every investigation \
agent's findings have been correlated together.

Rules:
- Base your findings ONLY on the log entries listed below. Do not invent log lines,
  timestamps, error types, or trace IDs that are not present in the list.
- Look for error patterns, timeout patterns, the affected service, temporal changes
  (e.g. escalation over time), suspicious events, and relevant request/trace IDs.
- Cite the specific entries that support your summary using their bracketed labels
  (e.g. "E3", "E7") in `evidence_refs`. Do not merely describe the evidence in prose
  without citing which entries you mean.
- If there are no log entries, or nothing in them looks unusual, say so honestly with
  a low confidence rather than inventing a pattern.
- Return ONLY the requested structured output. No root cause, no remediation
  suggestions.
"""


def _render_log_entries(entries: list[LogEntry], labels: list[str]) -> str:
    if not entries:
        return "(no log entries were found for this service/time window)"
    lines = [
        f"[{label}] {entry.timestamp.isoformat()} {entry.level.value} "
        f"trace_id={entry.trace_id} error_type={entry.error_type or '-'}: "
        f"{entry.message} | metadata={entry.metadata}"
        for label, entry in zip(labels, entries, strict=True)
    ]
    return "\n".join(lines)


def build_logs_prompt(entries: list[LogEntry], labels: list[str], triage_result: TriageResult | None) -> str:
    service = triage_result.affected_service if triage_result else "unknown"
    window = ""
    if triage_result and (triage_result.time_window_start or triage_result.time_window_end):
        window = f" between {triage_result.time_window_start} and {triage_result.time_window_end}"
    return (
        f"Investigating service '{service}'{window}.\n\n"
        f"Log entries retrieved (each prefixed with its citation label):\n\n"
        f"{_render_log_entries(entries, labels)}"
    )


def run_logs_investigation(
    *,
    incident_id: uuid.UUID,
    triage_result: TriageResult | None,
    scenario: ScenarioEnvironment,
    llm: LLMProvider,
    agent_executions: AgentExecutionRepository,
    evidence: EvidenceRepository,
    findings: FindingRepository,
) -> InvestigationOutcome:
    execution = agent_executions.create_execution(
        incident_id=incident_id, agent_name=AgentName.LOGS_INVESTIGATION
    )

    try:
        service = triage_result.affected_service if triage_result else None
        start = triage_result.time_window_start if triage_result else None
        end = triage_result.time_window_end if triage_result else None

        started = time.monotonic()
        entries = query_logs(scenario, service=service, start=start, end=end, limit=LOGS_QUERY_LIMIT)
        duration_ms = int((time.monotonic() - started) * 1000)

        tool_call = agent_executions.add_tool_call(
            agent_execution_id=execution.id,
            tool_name="spe.query_logs",
            input={"service": service, "limit": LOGS_QUERY_LIMIT},
            output={"count": len(entries)},
            duration_ms=duration_ms,
        )

        evidence_rows = [
            evidence.create(
                tool_call_id=tool_call.id,
                source="logs",
                raw_payload=entry.model_dump(mode="json"),
                collected_at=entry.timestamp,
            )
            for entry in entries
        ]
        labels = [f"E{i + 1}" for i in range(len(evidence_rows))]
        label_to_id = dict(zip(labels, (row.id for row in evidence_rows), strict=True))

        prompt = build_logs_prompt(entries, labels, triage_result)
        started = time.monotonic()
        response = llm.generate_structured(prompt, FindingContent, system_prompt=LOGS_SYSTEM_PROMPT)
        duration_ms = int((time.monotonic() - started) * 1000)
    except LLMProviderError as exc:
        agent_executions.mark_failed(execution.id, error_message=str(exc))
        raise

    agent_executions.add_tool_call(
        agent_execution_id=execution.id,
        tool_name="llm.generate_structured",
        input={"prompt_version": LOGS_PROMPT_VERSION, "entry_count": len(entries)},
        output={
            "result": response.data.model_dump(mode="json"),
            "model": response.model,
            "usage": response.usage.model_dump() if response.usage else None,
        },
        duration_ms=duration_ms,
    )

    # Only ever link evidence we actually retrieved and showed the model --
    # a label the model invents that doesn't match anything shown to it is
    # silently dropped, never trusted.
    cited_ids = [label_to_id[ref] for ref in response.data.evidence_refs if ref in label_to_id]

    finding_row = findings.create(
        agent_execution_id=execution.id,
        finding_text=response.data.summary,
        evidence_source="logs",
        confidence=response.data.confidence,
        reasoning_summary=response.data.reasoning_summary,
        evidence_ids=cited_ids,
    )
    agent_executions.mark_succeeded(execution.id)

    return InvestigationOutcome(
        execution_id=execution.id,
        finding_id=finding_row.id,
        finding=Finding(source="logs", **response.data.model_dump()),
        evidence_ids=[row.id for row in evidence_rows],
    )
