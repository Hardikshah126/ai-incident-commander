"""Common query contract every scenario generator implements.

Milestone 3 implements one scenario (NPlusOneScenario). This Protocol
exists so later scenarios (Milestone 14: memory leak, external API
slowdown, bad config, slow query) plug into the same
query_logs/query_metrics/query_deployments shape that future agents will
call as tools, without agents needing to know which scenario is active.
"""

from datetime import datetime
from typing import Protocol

from app.spe.models import DeploymentEvent, LogEntry, LogLevel, MetricName, MetricPoint


class ScenarioEnvironment(Protocol):
    def query_logs(
        self,
        *,
        service: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        level: LogLevel | None = None,
        trace_id: str | None = None,
    ) -> list[LogEntry]: ...

    def query_metrics(
        self,
        *,
        service: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        metric_name: MetricName | None = None,
    ) -> list[MetricPoint]: ...

    def query_deployments(
        self,
        *,
        service: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[DeploymentEvent]: ...

    def reset(self, seed: int | None = None) -> None: ...
