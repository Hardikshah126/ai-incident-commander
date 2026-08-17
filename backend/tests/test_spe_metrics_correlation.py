"""Baseline vs. degraded metric behavior, and deployment/metric-onset
timestamp correlation."""

from datetime import timedelta

from app.spe.models import MetricName
from app.spe.n_plus_one import NPlusOneScenario


def _values(points, metric_name: MetricName) -> list[float]:
    return [p.value for p in points if p.metric_name == metric_name]


def test_degraded_window_is_meaningfully_worse_than_baseline() -> None:
    scenario = NPlusOneScenario()

    # Sample the degraded *plateau*, not the exact error_onset_time instant
    # -- error_rate ramps from baseline to peak over the minute following
    # onset (metrics don't jump instantaneously), so error_onset_time
    # itself still reads close to baseline.
    baseline = scenario.query_metrics(end=scenario.deployment_time)
    degraded = scenario.query_metrics(start=scenario.error_onset_time + timedelta(minutes=2))

    baseline_latency = _values(baseline, MetricName.LATENCY_P99_MS)
    degraded_latency = _values(degraded, MetricName.LATENCY_P99_MS)
    assert max(baseline_latency) < 400
    assert min(degraded_latency) > 1500

    baseline_errors = _values(baseline, MetricName.ERROR_RATE)
    degraded_errors = _values(degraded, MetricName.ERROR_RATE)
    assert max(baseline_errors) < 1.0
    assert min(degraded_errors) > 10.0

    baseline_db_util = _values(baseline, MetricName.DB_CONNECTION_UTILIZATION_PCT)
    degraded_db_util = _values(degraded, MetricName.DB_CONNECTION_UTILIZATION_PCT)
    assert max(baseline_db_util) < 30.0
    assert min(degraded_db_util) > 80.0

    baseline_queries = _values(baseline, MetricName.DB_QUERY_COUNT)
    degraded_queries = _values(degraded, MetricName.DB_QUERY_COUNT)
    assert max(baseline_queries) * 5 < min(degraded_queries)


def test_deployment_timestamp_precedes_all_degradation_onsets() -> None:
    scenario = NPlusOneScenario()

    assert scenario.deployment_time < scenario.latency_onset_time
    assert scenario.latency_onset_time < scenario.db_saturation_time
    assert scenario.db_saturation_time < scenario.error_onset_time
    assert scenario.error_onset_time < scenario.end_time

    deployment = scenario.query_deployments()[0]
    assert deployment.timestamp == scenario.deployment_time


def test_query_count_ramp_starts_at_deployment_before_latency_ramp_starts() -> None:
    # db_query_count should already be climbing by the latency-onset time
    # (T2) -- the query-volume increase is the earliest-visible symptom,
    # latency follows it, not the other way around.
    scenario = NPlusOneScenario()

    just_before_deploy = scenario.query_metrics(
        end=scenario.deployment_time, metric_name=MetricName.DB_QUERY_COUNT
    )
    at_latency_onset = scenario.query_metrics(
        start=scenario.latency_onset_time,
        end=scenario.latency_onset_time,
        metric_name=MetricName.DB_QUERY_COUNT,
    )

    assert at_latency_onset[0].value > max(p.value for p in just_before_deploy) * 1.2


def test_metrics_are_evenly_spaced_one_minute_apart() -> None:
    scenario = NPlusOneScenario()

    request_count_points = sorted(
        scenario.query_metrics(metric_name=MetricName.REQUEST_COUNT), key=lambda p: p.timestamp
    )
    gaps = {
        (b.timestamp - a.timestamp).total_seconds()
        for a, b in zip(request_count_points, request_count_points[1:])
    }
    assert gaps == {60.0}
