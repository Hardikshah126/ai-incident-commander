"""Structured representations of simulated production data.

These are plain Pydantic models, not SQLAlchemy models -- the Simulated
Production Environment (SPE) is deliberately not persisted (see
docs/DECISIONS.md ADR-018). It is the data that future investigation
agents will query as evidence, not incident-investigation state itself.
"""

import enum
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class LogLevel(str, enum.Enum):
    INFO = "INFO"
    WARN = "WARN"
    ERROR = "ERROR"


class MetricName(str, enum.Enum):
    REQUEST_COUNT = "request_count"
    ERROR_RATE = "error_rate"
    LATENCY_P99_MS = "latency_p99_ms"
    DB_CONNECTION_UTILIZATION_PCT = "db_connection_utilization_pct"
    DB_QUERY_COUNT = "db_query_count"


class LogEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    timestamp: datetime
    service: str
    level: LogLevel
    message: str
    trace_id: str
    error_type: str | None = None
    metadata: dict[str, Any] = {}


class MetricPoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    timestamp: datetime
    service: str
    metric_name: MetricName
    value: float


class DeploymentEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    deployment_id: str
    timestamp: datetime
    service: str
    commit_sha: str
    version: str
    changed_files: list[str]
    change_summary: str
