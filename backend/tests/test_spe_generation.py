"""Scenario generation, seed determinism, and reset/regeneration.

No database involved -- the SPE is pure in-memory generation (see
docs/DECISIONS.md ADR-018), so these tests need no fixtures beyond the
scenario object itself.
"""

from app.spe.n_plus_one import NPlusOneScenario


def test_scenario_generates_logs_metrics_and_one_deployment() -> None:
    scenario = NPlusOneScenario()

    logs = scenario.query_logs()
    metrics = scenario.query_metrics()
    deployments = scenario.query_deployments()

    assert len(logs) > 0
    assert len(metrics) > 0
    assert len(deployments) == 1
    assert deployments[0].service == "candidate-search-service"
    assert deployments[0].timestamp == scenario.deployment_time


def test_same_seed_produces_identical_data() -> None:
    a = NPlusOneScenario(seed=7)
    b = NPlusOneScenario(seed=7)

    assert a.query_logs() == b.query_logs()
    assert a.query_metrics() == b.query_metrics()
    assert a.query_deployments() == b.query_deployments()


def test_different_seed_produces_different_data() -> None:
    a = NPlusOneScenario(seed=1)
    b = NPlusOneScenario(seed=2)

    assert a.query_logs() != b.query_logs()
    assert a.query_metrics() != b.query_metrics()
    # the deployment record's random-derived fields (id, commit_sha) should differ
    assert a.query_deployments()[0].deployment_id != b.query_deployments()[0].deployment_id


def test_reset_with_same_seed_reproduces_original_data() -> None:
    scenario = NPlusOneScenario(seed=7)
    original_logs = scenario.query_logs()
    original_metrics = scenario.query_metrics()
    original_deployments = scenario.query_deployments()

    scenario.reset()

    assert scenario.query_logs() == original_logs
    assert scenario.query_metrics() == original_metrics
    assert scenario.query_deployments() == original_deployments


def test_reset_with_different_seed_produces_different_data() -> None:
    scenario = NPlusOneScenario(seed=7)
    original_logs = scenario.query_logs()

    scenario.reset(seed=99)

    assert scenario.seed == 99
    assert scenario.query_logs() != original_logs
