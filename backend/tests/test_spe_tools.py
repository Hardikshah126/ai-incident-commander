"""Typed tool wrappers around the SPE (app/tools/spe_tools.py) --
retrieval, input validation, filtering, and result limits. No LLM, no
agent, no database -- pure functions over a real `NPlusOneScenario`."""

from datetime import timedelta

import pytest

from app.spe.models import LogLevel
from app.spe.n_plus_one import NPlusOneScenario
from app.tools.spe_tools import MAX_RESULT_LIMIT, query_deployments, query_logs, query_metrics


@pytest.fixture(scope="module")
def scenario() -> NPlusOneScenario:
    return NPlusOneScenario()


def test_query_logs_retrieves_real_scenario_data(scenario: NPlusOneScenario) -> None:
    entries = query_logs(scenario, limit=50)

    assert len(entries) == 50
    assert all(e.service == "candidate-search-service" for e in entries)


def test_query_logs_respects_the_limit(scenario: NPlusOneScenario) -> None:
    entries = query_logs(scenario, limit=3)

    assert len(entries) == 3


def test_query_logs_supports_time_filtering(scenario: NPlusOneScenario) -> None:
    baseline_only = query_logs(scenario, end=scenario.deployment_time, limit=MAX_RESULT_LIMIT)

    assert all(e.timestamp <= scenario.deployment_time for e in baseline_only)
    assert all(e.level is LogLevel.INFO for e in baseline_only)


def test_query_logs_supports_level_filtering(scenario: NPlusOneScenario) -> None:
    errors = query_logs(scenario, level=LogLevel.ERROR, limit=MAX_RESULT_LIMIT)

    assert len(errors) > 0
    assert all(e.level is LogLevel.ERROR for e in errors)


def test_query_logs_rejects_a_non_positive_limit(scenario: NPlusOneScenario) -> None:
    with pytest.raises(ValueError, match="limit"):
        query_logs(scenario, limit=0)
    with pytest.raises(ValueError, match="limit"):
        query_logs(scenario, limit=-1)


def test_query_logs_rejects_a_limit_over_the_maximum(scenario: NPlusOneScenario) -> None:
    with pytest.raises(ValueError, match="exceeds the maximum"):
        query_logs(scenario, limit=MAX_RESULT_LIMIT + 1)


def test_query_logs_rejects_an_inverted_time_window(scenario: NPlusOneScenario) -> None:
    with pytest.raises(ValueError, match="must not be after"):
        query_logs(scenario, start=scenario.end_time, end=scenario.start_time)


def test_query_metrics_retrieves_real_scenario_data(scenario: NPlusOneScenario) -> None:
    points = query_metrics(scenario, limit=MAX_RESULT_LIMIT)

    assert len(points) > 0
    assert all(p.service == "candidate-search-service" for p in points)


def test_query_metrics_filters_by_metric_name(scenario: NPlusOneScenario) -> None:
    from app.spe.models import MetricName

    points = query_metrics(scenario, metric_name=MetricName.ERROR_RATE, limit=MAX_RESULT_LIMIT)

    assert len(points) > 0
    assert all(p.metric_name is MetricName.ERROR_RATE for p in points)


def test_query_metrics_respects_the_limit(scenario: NPlusOneScenario) -> None:
    points = query_metrics(scenario, limit=5)

    assert len(points) == 5


def test_query_metrics_input_validation_matches_query_logs(scenario: NPlusOneScenario) -> None:
    with pytest.raises(ValueError, match="limit"):
        query_metrics(scenario, limit=0)
    with pytest.raises(ValueError, match="must not be after"):
        query_metrics(scenario, start=scenario.end_time, end=scenario.start_time)


def test_query_deployments_retrieves_real_scenario_data(scenario: NPlusOneScenario) -> None:
    deployments = query_deployments(scenario, limit=MAX_RESULT_LIMIT)

    assert len(deployments) == 1
    assert deployments[0].service == "candidate-search-service"


def test_query_deployments_supports_time_filtering(scenario: NPlusOneScenario) -> None:
    before_deploy = query_deployments(
        scenario, end=scenario.deployment_time - timedelta(minutes=1), limit=MAX_RESULT_LIMIT
    )

    assert before_deploy == []


def test_query_deployments_input_validation_matches_query_logs(scenario: NPlusOneScenario) -> None:
    with pytest.raises(ValueError, match="limit"):
        query_deployments(scenario, limit=-5)
    with pytest.raises(ValueError, match="exceeds the maximum"):
        query_deployments(scenario, limit=MAX_RESULT_LIMIT + 1)


def test_tools_never_return_more_than_what_the_scenario_actually_has(scenario: NPlusOneScenario) -> None:
    # a limit far larger than the dataset shouldn't fabricate extra rows
    all_logs_via_tool = query_logs(scenario, limit=MAX_RESULT_LIMIT)
    all_logs_via_scenario = scenario.query_logs()

    assert len(all_logs_via_tool) == min(len(all_logs_via_scenario), MAX_RESULT_LIMIT)
