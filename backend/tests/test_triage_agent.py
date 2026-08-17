"""Unit tests for the Triage Agent (app/agents/triage.py) -- `run_triage`
called directly, not through the graph. Uses `MockProvider` (no network,
no Gemini key) and the real Postgres `db_session` fixture (per
CLAUDE.md §10: never mock the database for anything touching
persistence correctness)."""

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agents.triage import Severity, TriageInputError, TriageResult, run_triage
from app.db.models import AgentName, ExecutionStatus
from app.llm import LLMMalformedResponseError, LLMProviderUnavailableError, MockProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.incident_repository import IncidentRepository


def _make_incident_id(db_session: Session) -> object:
    incident = IncidentRepository(db_session).create(title="test incident", raw_trigger={"service": "checkout-service"})
    return incident.id


def test_triage_result_rejects_out_of_range_confidence() -> None:
    with pytest.raises(ValidationError):
        TriageResult(
            severity=Severity.LOW,
            affected_service="checkout-service",
            summary="x",
            suspected_impact="x",
            investigation_plan=[],
            confidence=1.5,
            reasoning_summary="x",
        )


def test_triage_result_has_no_root_cause_field() -> None:
    # the Triage Agent classifies and plans; it must never diagnose
    assert "root_cause" not in TriageResult.model_fields
    assert "diagnosis" not in TriageResult.model_fields


def test_successful_triage_with_mock_provider(db_session: Session) -> None:
    incident_id = _make_incident_id(db_session)
    canned = TriageResult(
        severity=Severity.HIGH,
        affected_service="checkout-service",
        summary="elevated errors on checkout-service",
        suspected_impact="checkout requests failing for some users",
        investigation_plan=["logs", "metrics"],
        confidence=0.8,
        reasoning_summary="error rate spike reported in the trigger payload",
    )
    llm = MockProvider(next_data=canned)
    repo = AgentExecutionRepository(db_session)

    outcome = run_triage(
        incident_id=incident_id,
        raw_trigger={"service": "checkout-service"},
        llm=llm,
        agent_executions=repo,
    )

    assert outcome.result == canned
    execution = repo.get(outcome.execution_id)
    assert execution is not None
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert execution.agent_name is AgentName.TRIAGE
    assert execution.finished_at is not None
    assert execution.error_message is None


def test_provider_failure_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id = _make_incident_id(db_session)
    llm = MockProvider(next_error=LLMProviderUnavailableError("gemini is down"))
    repo = AgentExecutionRepository(db_session)

    with pytest.raises(LLMProviderUnavailableError):
        run_triage(incident_id=incident_id, raw_trigger={"service": "checkout-service"}, llm=llm, agent_executions=repo)

    executions = repo.list_for_incident(incident_id)
    assert len(executions) == 1
    assert executions[0].status is ExecutionStatus.FAILED
    assert "gemini is down" in executions[0].error_message


def test_malformed_structured_response_marks_execution_failed_and_raises(db_session: Session) -> None:
    incident_id = _make_incident_id(db_session)
    llm = MockProvider(next_error=LLMMalformedResponseError("response did not match TriageResult schema"))
    repo = AgentExecutionRepository(db_session)

    with pytest.raises(LLMMalformedResponseError):
        run_triage(incident_id=incident_id, raw_trigger={"service": "checkout-service"}, llm=llm, agent_executions=repo)

    executions = repo.list_for_incident(incident_id)
    assert len(executions) == 1
    assert executions[0].status is ExecutionStatus.FAILED
    assert "schema" in executions[0].error_message


def test_missing_raw_trigger_raises_before_calling_the_provider(db_session: Session) -> None:
    incident_id = _make_incident_id(db_session)
    repo = AgentExecutionRepository(db_session)

    class ExplodingProvider(MockProvider):
        def generate_structured(self, *args: object, **kwargs: object) -> object:
            raise AssertionError("must not call the provider when raw_trigger is empty")

    with pytest.raises(TriageInputError):
        run_triage(incident_id=incident_id, raw_trigger={}, llm=ExplodingProvider(), agent_executions=repo)

    executions = repo.list_for_incident(incident_id)
    assert len(executions) == 1
    assert executions[0].status is ExecutionStatus.FAILED
    assert "empty" in executions[0].error_message


def test_agent_execution_persists_model_and_usage_metadata(db_session: Session) -> None:
    incident_id = _make_incident_id(db_session)
    llm = MockProvider(model="mock-gemini-2.0-flash")
    repo = AgentExecutionRepository(db_session)

    outcome = run_triage(
        incident_id=incident_id, raw_trigger={"service": "checkout-service"}, llm=llm, agent_executions=repo
    )

    execution = repo.get(outcome.execution_id)
    tool_calls = list(execution.tool_calls)
    assert len(tool_calls) == 1
    assert tool_calls[0].tool_name == "llm.generate_structured"
    assert tool_calls[0].output["model"] == "mock-gemini-2.0-flash"
    assert tool_calls[0].output["usage"]["total_tokens"] > 0
    assert tool_calls[0].output["result"]["affected_service"] == outcome.result.affected_service
    assert tool_calls[0].duration_ms is not None
