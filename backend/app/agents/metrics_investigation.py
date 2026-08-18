"""Metrics Investigation Agent -- interprets metric behavior (request
count, error rate, latency, DB connection utilization, query count) for a
service/time window. Does NOT diagnose a root cause.

Queries each metric series separately and summarizes it (count/first/
last/min/max) deterministically in Python before building the prompt --
raw per-minute time series (up to hundreds of points across 5 metrics)
would be exactly the "entire SPE dataset in one giant prompt" this
milestone's tool design explicitly rules out. The full retrieved points
are still persisted as Evidence (one row per metric), so no fidelity is
lost -- only what's shown to the LLM is summarized.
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
from app.spe.models import MetricName, MetricPoint
from app.tools.spe_tools import query_metrics

METRICS_PROMPT_VERSION = "metrics-v1"
METRICS_QUERY_LIMIT_PER_METRIC = 30

METRICS_SYSTEM_PROMPT = f"""\
You are the Metrics Investigation agent for an automated incident-investigation system \
(prompt version: {METRICS_PROMPT_VERSION}).

Your job is to interpret the metric summaries listed below and report observations. \
You do NOT diagnose a root cause -- that happens later, only after every investigation \
agent's findings have been correlated together.

Rules:
- Base your findings ONLY on the metric summaries listed below. Do not invent metric
  values, trends, or timestamps that are not supported by the data given.
- Look for latency changes, error-rate changes, DB connection saturation, query-count
  amplification, and whether any metric's change lines up in time with the incident
  window you were given.
- Cite the specific metric summaries that support your conclusion using their
  bracketed labels (e.g. "E2") in `evidence_refs`.
- If the metrics look unremarkable, or there isn't enough data, say so honestly with a
  low confidence rather than inventing a pattern.
- Return ONLY the requested structured output. No root cause, no remediation
  suggestions.
"""


def _summarize_points(points: list[MetricPoint]) -> dict:
    if not points:
        return {"count": 0}
    values = [p.value for p in points]
    return {
        "count": len(points),
        "first": values[0],
        "last": values[-1],
        "min": min(values),
        "max": max(values),
    }


def _render_metric_summary(metric_name: MetricName, points: list[MetricPoint], label: str) -> str:
    summary = _summarize_points(points)
    if summary["count"] == 0:
        return f"[{label}] {metric_name.value}: no data points found"
    return (
        f"[{label}] {metric_name.value}: {summary['count']} point(s), "
        f"first={summary['first']}, last={summary['last']}, "
        f"min={summary['min']}, max={summary['max']}"
    )


def build_metrics_prompt(
    per_metric: dict[MetricName, list[MetricPoint]],
    labels: dict[MetricName, str],
    triage_result: TriageResult | None,
) -> str:
    service = triage_result.affected_service if triage_result else "unknown"
    window = ""
    if triage_result and (triage_result.time_window_start or triage_result.time_window_end):
        window = f" between {triage_result.time_window_start} and {triage_result.time_window_end}"
    lines = [_render_metric_summary(mn, pts, labels[mn]) for mn, pts in per_metric.items()]
    return (
        f"Investigating service '{service}'{window}.\n\n"
        f"Metric summaries retrieved (each prefixed with its citation label):\n\n" + "\n".join(lines)
    )


def run_metrics_investigation(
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
        incident_id=incident_id, agent_name=AgentName.METRICS_INVESTIGATION
    )

    try:
        service = triage_result.affected_service if triage_result else None
        start = triage_result.time_window_start if triage_result else None
        end = triage_result.time_window_end if triage_result else None

        started = time.monotonic()
        per_metric: dict[MetricName, list[MetricPoint]] = {
            metric_name: query_metrics(
                scenario,
                service=service,
                start=start,
                end=end,
                metric_name=metric_name,
                limit=METRICS_QUERY_LIMIT_PER_METRIC,
            )
            for metric_name in MetricName
        }
        duration_ms = int((time.monotonic() - started) * 1000)

        tool_call = agent_executions.add_tool_call(
            agent_execution_id=execution.id,
            tool_name="spe.query_metrics",
            input={
                "service": service,
                "metrics": [m.value for m in MetricName],
                "limit_per_metric": METRICS_QUERY_LIMIT_PER_METRIC,
            },
            output={mn.value: len(pts) for mn, pts in per_metric.items()},
            duration_ms=duration_ms,
        )

        # Unlike logs/deployments (open-ended event streams -- zero
        # matches means zero evidence rows), metrics are a fixed, known
        # set of 5 named series. One evidence row per metric name
        # regardless of whether points were found is deliberate: "we
        # checked db_query_count in this window and it had no data" is
        # itself faithful evidence of absence, not a fabricated claim.
        labels: dict[MetricName, str] = {}
        evidence_rows = {}
        for i, (metric_name, points) in enumerate(per_metric.items()):
            label = f"E{i + 1}"
            labels[metric_name] = label
            evidence_rows[metric_name] = evidence.create(
                tool_call_id=tool_call.id,
                source="metrics",
                raw_payload={
                    "metric_name": metric_name.value,
                    "points": [p.model_dump(mode="json") for p in points],
                },
                collected_at=points[0].timestamp if points else None,
            )

        prompt = build_metrics_prompt(per_metric, labels, triage_result)
        started = time.monotonic()
        response = llm.generate_structured(prompt, FindingContent, system_prompt=METRICS_SYSTEM_PROMPT)
        duration_ms = int((time.monotonic() - started) * 1000)
    except LLMProviderError as exc:
        agent_executions.mark_failed(execution.id, error_message=str(exc))
        raise

    agent_executions.add_tool_call(
        agent_execution_id=execution.id,
        tool_name="llm.generate_structured",
        input={
            "prompt_version": METRICS_PROMPT_VERSION,
            "point_count": sum(len(pts) for pts in per_metric.values()),
        },
        output={
            "result": response.data.model_dump(mode="json"),
            "model": response.model,
            "usage": response.usage.model_dump() if response.usage else None,
        },
        duration_ms=duration_ms,
    )

    label_to_id = {label: evidence_rows[mn].id for mn, label in labels.items()}
    cited_ids = [label_to_id[ref] for ref in response.data.evidence_refs if ref in label_to_id]

    finding_row = findings.create(
        agent_execution_id=execution.id,
        finding_text=response.data.summary,
        evidence_source="metrics",
        confidence=response.data.confidence,
        reasoning_summary=response.data.reasoning_summary,
        evidence_ids=cited_ids,
    )
    agent_executions.mark_succeeded(execution.id)

    return InvestigationOutcome(
        execution_id=execution.id,
        finding_id=finding_row.id,
        finding=Finding(source="metrics", **response.data.model_dump()),
        evidence_ids=[row.id for row in evidence_rows.values()],
    )
