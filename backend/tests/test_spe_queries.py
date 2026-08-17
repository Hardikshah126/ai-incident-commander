"""query_logs/query_metrics/query_deployments filtering behavior."""

from datetime import timedelta

from app.spe.models import LogLevel, MetricName
from app.spe.n_plus_one import NPlusOneScenario


def test_query_logs_filters_by_service() -> None:
    scenario = NPlusOneScenario()

    assert len(scenario.query_logs(service="candidate-search-service")) > 0
    assert scenario.query_logs(service="some-other-service") == []


def test_query_logs_filters_by_time_range() -> None:
    scenario = NPlusOneScenario()

    window_end = scenario.start_time + timedelta(minutes=5)
    early = scenario.query_logs(end=window_end)

    assert len(early) > 0
    assert all(entry.timestamp <= window_end for entry in early)
    assert len(early) < len(scenario.query_logs())


def test_query_logs_filters_by_level() -> None:
    scenario = NPlusOneScenario()

    info_only = scenario.query_logs(level=LogLevel.INFO)

    assert len(info_only) > 0
    assert all(entry.level is LogLevel.INFO for entry in info_only)


def test_query_logs_filters_by_trace_id() -> None:
    scenario = NPlusOneScenario()
    some_entry = scenario.query_logs()[10]

    matched = scenario.query_logs(trace_id=some_entry.trace_id)

    assert len(matched) == 1
    assert matched[0] == some_entry


def test_query_metrics_filters_by_metric_name() -> None:
    scenario = NPlusOneScenario()

    latency_only = scenario.query_metrics(metric_name=MetricName.LATENCY_P99_MS)

    assert len(latency_only) > 0
    assert all(p.metric_name is MetricName.LATENCY_P99_MS for p in latency_only)
    assert len(latency_only) < len(scenario.query_metrics())


def test_query_metrics_filters_by_service_and_time_range() -> None:
    scenario = NPlusOneScenario()

    window_end = scenario.start_time + timedelta(minutes=10)
    result = scenario.query_metrics(service="candidate-search-service", end=window_end)

    assert len(result) > 0
    assert all(p.timestamp <= window_end for p in result)

    assert scenario.query_metrics(service="unknown-service") == []


def test_query_deployments_filters_by_service_and_time_range() -> None:
    scenario = NPlusOneScenario()

    assert len(scenario.query_deployments(service="candidate-search-service")) == 1
    assert scenario.query_deployments(service="unknown-service") == []

    before_deploy = scenario.query_deployments(end=scenario.deployment_time - timedelta(minutes=1))
    assert before_deploy == []

    after_deploy = scenario.query_deployments(start=scenario.deployment_time)
    assert len(after_deploy) == 1
