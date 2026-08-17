"""Typed tool wrappers around the Simulated Production Environment's query
interface (app/spe/base.py's `ScenarioEnvironment` Protocol).

"Agents reason over evidence. Tools retrieve evidence." (docs/ARCHITECTURE.md
§4 implementation notes.) Investigation agents call these functions, never
a scenario's own internals (e.g. NPlusOneScenario's private `_logs`/
`_metrics`/`_deployments` lists) -- these wrappers only ever call the
public `ScenarioEnvironment` methods, add input validation, and enforce a
result-count ceiling so a single tool call can't dump an entire scenario's
dataset into a prompt.

Pure functions: no LLM import, no agent import, no database import --
independently unit-testable against any `ScenarioEnvironment`.
"""

from datetime import datetime

from app.spe.base import ScenarioEnvironment
from app.spe.models import DeploymentEvent, LogEntry, LogLevel, MetricName, MetricPoint

MAX_RESULT_LIMIT = 200


def _validate_window(start: datetime | None, end: datetime | None) -> None:
    if start is not None and end is not None and start > end:
        raise ValueError(f"start ({start.isoformat()}) must not be after end ({end.isoformat()})")


def _validate_limit(limit: int) -> None:
    if limit <= 0:
        raise ValueError(f"limit must be a positive integer, got {limit}")
    if limit > MAX_RESULT_LIMIT:
        raise ValueError(f"limit {limit} exceeds the maximum of {MAX_RESULT_LIMIT}")


def query_logs(
    env: ScenarioEnvironment,
    *,
    service: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    level: LogLevel | None = None,
    trace_id: str | None = None,
    limit: int = 20,
) -> list[LogEntry]:
    _validate_window(start, end)
    _validate_limit(limit)
    results = env.query_logs(service=service, start=start, end=end, level=level, trace_id=trace_id)
    return results[:limit]


def query_metrics(
    env: ScenarioEnvironment,
    *,
    service: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    metric_name: MetricName | None = None,
    limit: int = 30,
) -> list[MetricPoint]:
    _validate_window(start, end)
    _validate_limit(limit)
    results = env.query_metrics(service=service, start=start, end=end, metric_name=metric_name)
    return results[:limit]


def query_deployments(
    env: ScenarioEnvironment,
    *,
    service: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = 5,
) -> list[DeploymentEvent]:
    _validate_window(start, end)
    _validate_limit(limit)
    results = env.query_deployments(service=service, start=start, end=end)
    return results[:limit]
