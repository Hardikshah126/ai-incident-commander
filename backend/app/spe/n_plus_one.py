"""Deterministic, seedable N+1 database query regression scenario.

Timeline (see docs/ARCHITECTURE.md §8 for the narrative):

    T0  start_time            baseline traffic, nothing unusual
    T1  T0 + 30 min           deployment: candidate search ranking now
                               fetches per-candidate skill match details
    T2  T1 +  2 min           p99 latency begins climbing
    T3  T1 +  5 min           DB connection pool utilization begins climbing
    T4  T1 + 10 min           connection pool exhausted; timeouts/errors spike
    end T0 + 60 min           degraded state persists through end of window

Nothing in the generated evidence states "N+1" or names a root cause -- the
deployment's changed_files/change_summary describe a plausible feature
change (per-candidate skill lookups), and the metrics/logs show query
volume, latency, connection utilization, and errors escalating in that
causal order. An investigating agent has to correlate across all three
sources to arrive at the N+1 hypothesis; see
backend/tests/test_spe_evidence.py.

All data is generated in memory from a single seeded `random.Random`
instance in a fixed generation order (deployment, then metrics, then
logs) -- no wall-clock time, no unseeded randomness -- so two instances
constructed with the same (seed, start_time) always produce identical
data. See docs/DECISIONS.md ADR-018.
"""

import random
from datetime import datetime, timedelta, timezone

from app.spe.models import DeploymentEvent, LogEntry, LogLevel, MetricName, MetricPoint

SERVICE_NAME = "candidate-search-service"

DEFAULT_SEED = 42
DEFAULT_START_TIME = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)

# Offsets in minutes from start_time / from the deployment, per the timeline above.
BASELINE_DURATION_MIN = 30
LATENCY_ONSET_OFFSET_MIN = 2
DB_SATURATION_OFFSET_MIN = 5
ERROR_ONSET_OFFSET_MIN = 10
TOTAL_DURATION_MIN = 60

# Per-metric baseline -> degraded-plateau targets.
_BASELINE_QUERIES_PER_REQUEST = 3.0
_PEAK_QUERIES_PER_REQUEST = 55.0
_BASELINE_LATENCY_MS = 200.0
_PEAK_LATENCY_MS = 2500.0
_BASELINE_DB_UTIL_PCT = 20.0
_PEAK_DB_UTIL_PCT = 97.0
_BASELINE_ERROR_RATE_PCT = 0.2
_PEAK_ERROR_RATE_PCT = 22.0
_BASELINE_REQUEST_COUNT = 130.0
_PEAK_REQUEST_COUNT = 150.0  # mild bump from client retries once errors start

DB_POOL_SIZE = 20


def _ramp(t_min: float, onset_min: float, plateau_min: float, baseline: float, peak: float) -> float:
    """baseline before onset_min, linear ramp to peak by plateau_min, peak after."""
    if t_min <= onset_min:
        return baseline
    if t_min >= plateau_min:
        return peak
    frac = (t_min - onset_min) / (plateau_min - onset_min)
    return baseline + frac * (peak - baseline)


class NPlusOneScenario:
    """The N+1 database query regression scenario (Milestone 3, scenario 1)."""

    def __init__(self, seed: int = DEFAULT_SEED, start_time: datetime = DEFAULT_START_TIME) -> None:
        self.seed = seed
        self.start_time = start_time
        self.deployment_time = start_time + timedelta(minutes=BASELINE_DURATION_MIN)
        self.latency_onset_time = self.deployment_time + timedelta(minutes=LATENCY_ONSET_OFFSET_MIN)
        self.db_saturation_time = self.deployment_time + timedelta(minutes=DB_SATURATION_OFFSET_MIN)
        self.error_onset_time = self.deployment_time + timedelta(minutes=ERROR_ONSET_OFFSET_MIN)
        self.end_time = start_time + timedelta(minutes=TOTAL_DURATION_MIN)

        self._deployments: list[DeploymentEvent] = []
        self._metrics: list[MetricPoint] = []
        self._logs: list[LogEntry] = []
        self._generate()

    def reset(self, seed: int | None = None) -> None:
        """Regenerate the scenario from scratch. With no seed, reproduces
        the exact same data (nothing is persisted, so there is nothing
        else to clean up)."""
        if seed is not None:
            self.seed = seed
        self._deployments = []
        self._metrics = []
        self._logs = []
        self._generate()

    # -- generation ---------------------------------------------------

    def _generate(self) -> None:
        rng = random.Random(self.seed)
        self._generate_deployment(rng)
        self._generate_metrics(rng)
        self._generate_logs(rng)

    def _minutes_from_start(self, t: datetime) -> float:
        return (t - self.start_time).total_seconds() / 60.0

    def _queries_per_request(self, t_min: float) -> float:
        t1 = self._minutes_from_start(self.deployment_time)
        t4 = self._minutes_from_start(self.error_onset_time)
        return _ramp(t_min, t1, t4, _BASELINE_QUERIES_PER_REQUEST, _PEAK_QUERIES_PER_REQUEST)

    def _latency_ms(self, t_min: float) -> float:
        t2 = self._minutes_from_start(self.latency_onset_time)
        t4 = self._minutes_from_start(self.error_onset_time)
        return _ramp(t_min, t2, t4, _BASELINE_LATENCY_MS, _PEAK_LATENCY_MS)

    def _db_util_pct(self, t_min: float) -> float:
        t3 = self._minutes_from_start(self.db_saturation_time)
        t4 = self._minutes_from_start(self.error_onset_time)
        return _ramp(t_min, t3, t4, _BASELINE_DB_UTIL_PCT, _PEAK_DB_UTIL_PCT)

    def _error_rate_pct(self, t_min: float) -> float:
        t4 = self._minutes_from_start(self.error_onset_time)
        return _ramp(t_min, t4, t4 + 1.0, _BASELINE_ERROR_RATE_PCT, _PEAK_ERROR_RATE_PCT)

    def _request_count(self, t_min: float) -> float:
        t4 = self._minutes_from_start(self.error_onset_time)
        return _ramp(t_min, t4, t4 + 3.0, _BASELINE_REQUEST_COUNT, _PEAK_REQUEST_COUNT)

    def _generate_deployment(self, rng: random.Random) -> None:
        deployment = DeploymentEvent(
            deployment_id=f"deploy-{rng.getrandbits(24):06x}",
            timestamp=self.deployment_time,
            service=SERVICE_NAME,
            commit_sha=f"{rng.getrandbits(160):040x}",
            version=f"1.{rng.randint(4, 9)}.0",
            changed_files=[
                "services/candidate_search/ranking.py",
                "services/candidate_search/skills_repository.py",
                "services/candidate_search/serializers.py",
            ],
            change_summary=(
                "Add per-candidate skill match scoring to search results. "
                "Ranking now fetches detailed skill breakdown for each "
                "candidate in the result set before returning the response."
            ),
        )
        self._deployments.append(deployment)

    def _generate_metrics(self, rng: random.Random) -> None:
        for minute in range(TOTAL_DURATION_MIN + 1):
            t = self.start_time + timedelta(minutes=minute)
            t_min = float(minute)

            request_count = self._request_count(t_min) * rng.uniform(0.92, 1.08)
            queries_per_request = self._queries_per_request(t_min) * rng.uniform(0.9, 1.1)
            latency = self._latency_ms(t_min) * rng.uniform(0.9, 1.1)
            db_util = min(100.0, self._db_util_pct(t_min) * rng.uniform(0.95, 1.05))
            error_rate = self._error_rate_pct(t_min) * rng.uniform(0.85, 1.15)

            points = [
                (MetricName.REQUEST_COUNT, round(request_count, 1)),
                (MetricName.ERROR_RATE, round(error_rate, 3)),
                (MetricName.LATENCY_P99_MS, round(latency, 1)),
                (MetricName.DB_CONNECTION_UTILIZATION_PCT, round(db_util, 1)),
                (MetricName.DB_QUERY_COUNT, round(request_count * queries_per_request, 0)),
            ]
            for metric_name, value in points:
                self._metrics.append(
                    MetricPoint(timestamp=t, service=SERVICE_NAME, metric_name=metric_name, value=value)
                )

    def _generate_logs(self, rng: random.Random) -> None:
        t3_min = self._minutes_from_start(self.db_saturation_time)
        t4_min = self._minutes_from_start(self.error_onset_time)

        elapsed_sec = 0.0
        total_sec = TOTAL_DURATION_MIN * 60
        while elapsed_sec <= total_sec:
            t = self.start_time + timedelta(seconds=elapsed_sec)
            t_min = elapsed_sec / 60.0
            trace_id = f"trace-{rng.getrandbits(48):012x}"

            queries = max(1, round(self._queries_per_request(t_min) * rng.uniform(0.85, 1.15)))
            duration_ms = round(self._latency_ms(t_min) * rng.uniform(0.3, 1.1), 1)
            pool_util = min(100.0, self._db_util_pct(t_min) * rng.uniform(0.9, 1.05))
            pool_in_use = min(DB_POOL_SIZE, round(DB_POOL_SIZE * pool_util / 100))

            level: LogLevel
            if t_min >= t4_min:
                roll = rng.random()
                level = LogLevel.ERROR if roll < 0.65 else (LogLevel.WARN if roll < 0.85 else LogLevel.INFO)
            elif t_min >= t3_min:
                frac = min(1.0, (t_min - t3_min) / max(1e-6, (t4_min - t3_min)))
                level = LogLevel.WARN if rng.random() < (0.15 + 0.65 * frac) else LogLevel.INFO

            else:
                level = LogLevel.INFO

            if level is LogLevel.ERROR:
                error_type = "QueryTimeoutError" if rng.random() < 0.6 else "ConnectionPoolExhaustedError"
                if error_type == "QueryTimeoutError":
                    message = "timed out waiting for an available database connection"
                    wait_ms = rng.randint(4500, 6000)
                else:
                    message = "no available connections in the database pool"
                    wait_ms = rng.randint(5000, 8000)
                entry = LogEntry(
                    timestamp=t,
                    service=SERVICE_NAME,
                    level=level,
                    message=message,
                    trace_id=trace_id,
                    error_type=error_type,
                    metadata={
                        "pool_size": DB_POOL_SIZE,
                        "pool_in_use": DB_POOL_SIZE,
                        "wait_ms": wait_ms,
                        "db_query_count": queries,
                    },
                )
            elif level is LogLevel.WARN:
                entry = LogEntry(
                    timestamp=t,
                    service=SERVICE_NAME,
                    level=level,
                    message="database connection pool utilization high",
                    trace_id=trace_id,
                    metadata={
                        "pool_size": DB_POOL_SIZE,
                        "pool_in_use": pool_in_use,
                        "pool_utilization_pct": round(pool_util, 1),
                        "db_query_count": queries,
                        "duration_ms": duration_ms,
                    },
                )
            else:
                entry = LogEntry(
                    timestamp=t,
                    service=SERVICE_NAME,
                    level=level,
                    message="candidate search request completed",
                    trace_id=trace_id,
                    metadata={
                        "db_query_count": queries,
                        "duration_ms": duration_ms,
                        "candidate_count": rng.randint(8, 25),
                    },
                )
            self._logs.append(entry)

            elapsed_sec += rng.uniform(8.0, 22.0)

    # -- query interface ------------------------------------------------

    def query_logs(
        self,
        *,
        service: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        level: LogLevel | None = None,
        trace_id: str | None = None,
    ) -> list[LogEntry]:
        results: list[LogEntry] = self._logs
        if service is not None:
            results = [e for e in results if e.service == service]
        if start is not None:
            results = [e for e in results if e.timestamp >= start]
        if end is not None:
            results = [e for e in results if e.timestamp <= end]
        if level is not None:
            results = [e for e in results if e.level == level]
        if trace_id is not None:
            results = [e for e in results if e.trace_id == trace_id]
        return list(results)

    def query_metrics(
        self,
        *,
        service: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        metric_name: MetricName | None = None,
    ) -> list[MetricPoint]:
        results: list[MetricPoint] = self._metrics
        if service is not None:
            results = [p for p in results if p.service == service]
        if start is not None:
            results = [p for p in results if p.timestamp >= start]
        if end is not None:
            results = [p for p in results if p.timestamp <= end]
        if metric_name is not None:
            results = [p for p in results if p.metric_name == metric_name]
        return list(results)

    def query_deployments(
        self,
        *,
        service: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[DeploymentEvent]:
        results: list[DeploymentEvent] = self._deployments
        if service is not None:
            results = [d for d in results if d.service == service]
        if start is not None:
            results = [d for d in results if d.timestamp >= start]
        if end is not None:
            results = [d for d in results if d.timestamp <= end]
        return list(results)
