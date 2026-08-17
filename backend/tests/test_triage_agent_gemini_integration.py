"""Manual/explicit real-Gemini integration test for the Triage Agent.

NOT part of the default test run: automatically skipped unless a real
GEMINI_API_KEY is present in the environment. When it does run, it makes
one real, metered call to the Gemini API. See docs/DEVELOPMENT.md "LLM
Provider" -> "Switching to real Gemini" for how to set GEMINI_API_KEY,
then run this file explicitly:

    pytest tests/test_triage_agent_gemini_integration.py -v -m integration
"""

import os

import pytest

from app.agents.triage import TriageResult, run_triage
from app.config import Settings
from app.llm import GeminiProvider
from app.repositories.agent_execution_repository import AgentExecutionRepository
from app.repositories.incident_repository import IncidentRepository

pytestmark = pytest.mark.integration

_HAS_REAL_GEMINI_KEY = bool(os.environ.get("GEMINI_API_KEY"))


@pytest.mark.skipif(not _HAS_REAL_GEMINI_KEY, reason="requires a real GEMINI_API_KEY in the environment")
def test_real_gemini_triage_smoke_test(db_session: object) -> None:
    settings = Settings()
    llm = GeminiProvider(api_key=settings.gemini_api_key.get_secret_value(), model=settings.gemini_model)
    incident = IncidentRepository(db_session).create(
        title="gemini smoke test", raw_trigger={"service": "checkout-service", "severity": "high"}
    )
    repo = AgentExecutionRepository(db_session)

    outcome = run_triage(
        incident_id=incident.id,
        raw_trigger={
            "service": "checkout-service",
            "severity": "high",
            "message": "elevated 5xx error rate on the checkout API",
        },
        llm=llm,
        agent_executions=repo,
    )

    assert isinstance(outcome.result, TriageResult)
    assert outcome.result.affected_service
    assert outcome.result.reasoning_summary
    print(f"\nReal Gemini triage result: {outcome.result}")
