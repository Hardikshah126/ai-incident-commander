"""Log timestamp correlation with the incident timeline, and a check that
the generated evidence is sufficient to support the N+1 hypothesis
without ever encoding that conclusion directly (docs/ROADMAP.md
Milestone 3 acceptance criteria)."""

from app.spe.models import LogLevel
from app.spe.n_plus_one import NPlusOneScenario

_FORBIDDEN_TERMS = (
    "n+1",
    "n plus one",
    "n_plus_one",
    "root cause",
    "bug",
)


def test_no_error_or_warn_logs_before_db_saturation_onset() -> None:
    scenario = NPlusOneScenario()

    early_logs = scenario.query_logs(end=scenario.db_saturation_time)

    assert all(entry.level is LogLevel.INFO for entry in early_logs)


def test_error_logs_are_confined_to_after_error_onset() -> None:
    scenario = NPlusOneScenario()

    error_logs = scenario.query_logs(level=LogLevel.ERROR)

    assert len(error_logs) > 0
    assert all(entry.timestamp >= scenario.error_onset_time for entry in error_logs)
    assert all(
        entry.error_type in {"QueryTimeoutError", "ConnectionPoolExhaustedError"}
        for entry in error_logs
    )


def test_warn_logs_appear_between_db_saturation_and_error_onset() -> None:
    scenario = NPlusOneScenario()

    warn_logs = scenario.query_logs(
        level=LogLevel.WARN, start=scenario.db_saturation_time, end=scenario.error_onset_time
    )

    assert len(warn_logs) > 0


def test_log_timestamps_stay_within_the_scenario_window() -> None:
    scenario = NPlusOneScenario()

    logs = scenario.query_logs()

    assert all(scenario.start_time <= entry.timestamp <= scenario.end_time for entry in logs)


def test_evidence_supports_n_plus_one_hypothesis_without_stating_it() -> None:
    scenario = NPlusOneScenario()

    deployment = scenario.query_deployments()[0]
    all_text = " ".join(
        [deployment.change_summary.lower(), *[f.lower() for f in deployment.changed_files]]
    )
    for entry in scenario.query_logs():
        all_text += " " + entry.message.lower()
        if entry.error_type:
            all_text += " " + entry.error_type.lower()

    for term in _FORBIDDEN_TERMS:
        assert term not in all_text, f"evidence must not name the diagnosis ({term!r} found)"

    # But the *ingredients* to reach the diagnosis must be present:
    # a deployment that plausibly does per-candidate DB lookups...
    assert "skill" in deployment.change_summary.lower()
    assert "candidate" in deployment.change_summary.lower()
    # ...and logs that show DB connection exhaustion, which an
    # investigating agent must correlate with the deployment and the
    # climbing query-count metric to arrive at the N+1 hypothesis.
    error_logs = scenario.query_logs(level=LogLevel.ERROR)
    assert any("connection" in entry.message.lower() for entry in error_logs)
    assert any(entry.metadata.get("db_query_count", 0) > 30 for entry in error_logs)
