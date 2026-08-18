"""Deployment Investigation Agent -- interprets recent deployment metadata
for a service/time window. Does NOT claim that a deployment caused the
incident; only reports what deployments occurred and their temporal
relationship to the incident window. Causal attribution across all three
investigation agents' findings is Milestone 8 (Root Cause Analysis).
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
from app.spe.models import DeploymentEvent
from app.tools.spe_tools import query_deployments

DEPLOYMENTS_PROMPT_VERSION = "deployment-v1"
DEPLOYMENTS_QUERY_LIMIT = 5

DEPLOYMENTS_SYSTEM_PROMPT = f"""\
You are the Deployment Investigation agent for an automated incident-investigation \
system (prompt version: {DEPLOYMENTS_PROMPT_VERSION}).

Your job is to interpret the deployment records listed below and report observations. \
You do NOT diagnose a root cause, and you must NOT claim that any deployment caused \
the incident -- you only report what deployed, when, and how that timing relates to \
the incident window. Causal attribution happens later, only after every investigation \
agent's findings have been correlated together.

Rules:
- Base your findings ONLY on the deployment records listed below. Do not invent
  deployment ids, timestamps, commit SHAs, versions, or changed files that are not
  present in the list.
- Report: recent deployment timing, the affected service, commit/version, changed
  files, the change summary, and the temporal relationship to the incident window
  (e.g. "this deployment landed 10 minutes before the reported onset").
- Cite the specific deployment records that support your summary using their
  bracketed labels (e.g. "E1") in `evidence_refs`.
- If there are no deployments in the window, say so honestly with a low confidence
  rather than inventing one.
- Return ONLY the requested structured output. No root cause, no causal claims, no
  remediation suggestions.
"""


def _render_deployments(deployments: list[DeploymentEvent], labels: list[str]) -> str:
    if not deployments:
        return "(no deployments were found for this service/time window)"
    lines = [
        f"[{label}] {d.timestamp.isoformat()} {d.service} v{d.version} "
        f"({d.commit_sha[:12]}): {d.change_summary} | changed_files={d.changed_files}"
        for label, d in zip(labels, deployments, strict=True)
    ]
    return "\n".join(lines)


def build_deployment_prompt(
    deployments: list[DeploymentEvent], labels: list[str], triage_result: TriageResult | None
) -> str:
    service = triage_result.affected_service if triage_result else "unknown"
    window = ""
    if triage_result and (triage_result.time_window_start or triage_result.time_window_end):
        window = f" between {triage_result.time_window_start} and {triage_result.time_window_end}"
    return (
        f"Investigating service '{service}'{window}.\n\n"
        f"Deployment records retrieved (each prefixed with its citation label):\n\n"
        f"{_render_deployments(deployments, labels)}"
    )


def run_deployment_investigation(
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
        incident_id=incident_id, agent_name=AgentName.DEPLOYMENT_INVESTIGATION
    )

    try:
        service = triage_result.affected_service if triage_result else None
        start = triage_result.time_window_start if triage_result else None
        end = triage_result.time_window_end if triage_result else None

        started = time.monotonic()
        deployments = query_deployments(
            scenario, service=service, start=start, end=end, limit=DEPLOYMENTS_QUERY_LIMIT
        )
        duration_ms = int((time.monotonic() - started) * 1000)

        tool_call = agent_executions.add_tool_call(
            agent_execution_id=execution.id,
            tool_name="spe.query_deployments",
            input={"service": service, "limit": DEPLOYMENTS_QUERY_LIMIT},
            output={"count": len(deployments)},
            duration_ms=duration_ms,
        )

        evidence_rows = [
            evidence.create(
                tool_call_id=tool_call.id,
                source="deployment",
                raw_payload=d.model_dump(mode="json"),
                collected_at=d.timestamp,
            )
            for d in deployments
        ]
        labels = [f"E{i + 1}" for i in range(len(evidence_rows))]
        label_to_id = dict(zip(labels, (row.id for row in evidence_rows), strict=True))

        prompt = build_deployment_prompt(deployments, labels, triage_result)
        started = time.monotonic()
        response = llm.generate_structured(prompt, FindingContent, system_prompt=DEPLOYMENTS_SYSTEM_PROMPT)
        duration_ms = int((time.monotonic() - started) * 1000)
    except LLMProviderError as exc:
        agent_executions.mark_failed(execution.id, error_message=str(exc))
        raise

    agent_executions.add_tool_call(
        agent_execution_id=execution.id,
        tool_name="llm.generate_structured",
        input={"prompt_version": DEPLOYMENTS_PROMPT_VERSION, "deployment_count": len(deployments)},
        output={
            "result": response.data.model_dump(mode="json"),
            "model": response.model,
            "usage": response.usage.model_dump() if response.usage else None,
        },
        duration_ms=duration_ms,
    )

    cited_ids = [label_to_id[ref] for ref in response.data.evidence_refs if ref in label_to_id]

    finding_row = findings.create(
        agent_execution_id=execution.id,
        finding_text=response.data.summary,
        evidence_source="deployment",
        confidence=response.data.confidence,
        reasoning_summary=response.data.reasoning_summary,
        evidence_ids=cited_ids,
    )
    agent_executions.mark_succeeded(execution.id)

    return InvestigationOutcome(
        execution_id=execution.id,
        finding_id=finding_row.id,
        finding=Finding(source="deployment", **response.data.model_dump()),
        evidence_ids=[row.id for row in evidence_rows],
    )
