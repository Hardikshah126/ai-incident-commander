import re
import uuid
from collections.abc import Callable, Generator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.agents.action_planner import ActionPlanContent
from app.agents.finding import FindingContent
from app.agents.rca import RCAHypothesisContent, RCAResultContent
from app.agents.report import ReportContent
from app.agents.triage import Severity, TriageResult
from app.agents.verification import VerificationContent, VerificationStatus
from app.config import get_settings
from app.db.models import Incident, RiskLevel
from app.llm import MockProvider
from app.repositories.incident_repository import IncidentRepository


@pytest.fixture(scope="session")
def db_engine() -> Engine:
    """Engine for the real Postgres container from docker-compose.yml.

    Assumes `alembic upgrade head` has already been run against this
    database (see docs/DEVELOPMENT.md) -- these tests exercise the schema,
    not migration application itself (that's tests/test_migrations.py).
    """
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@pytest.fixture
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """A Session bound to a connection whose outer transaction is always
    rolled back, so every test starts from a clean slate and no test
    leaves data behind -- no separate test database required.
    """
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def real_incident_id(db_engine: Engine) -> Generator[uuid.UUID, None, None]:
    """A real, committed Incident row, for tests that exercise code which
    opens its own session per call (e.g. the real triage graph node --
    see app.graph.nodes.make_triage_node) and therefore can't participate
    in `db_session`'s rolled-back transaction. Deletes the incident
    (cascading to anything created under it) after the test.
    """
    with Session(bind=db_engine) as session:
        incident = IncidentRepository(session).create(title="graph integration test incident", raw_trigger={})
        session.commit()
        incident_id = incident.id

    yield incident_id

    with Session(bind=db_engine) as session:
        incident = session.get(Incident, incident_id)
        if incident is not None:
            session.delete(incident)
            session.commit()


class _CoherentMockProvider(MockProvider):
    """A MockProvider that returns internally-consistent, realistic
    responses for whatever schema a real graph run asks for
    (`TriageResult` for triage, `FindingContent` for each investigation
    agent, `RCAResultContent` for RCA) instead of relying on generic
    auto-fill.

    Auto-fill (the base `MockProvider`'s default) produces random-but-valid
    values with no guarantee of a matching service name or of confidence
    landing above/below any particular threshold -- fine for testing a
    single provider call in isolation, but unusable for a graph-level test
    that needs the *whole run* to reliably reach a specific path (e.g.
    "confidence >= 0.7 -> agreement"). An explicit `next_data`/`next_error`
    set by the test still takes precedence over this default, so tests can
    still target one specific call (e.g. force one branch's LLM call to
    fail) while every other call in the same run stays coherent.

    `FindingContent.evidence_refs` cites "E1": the Metrics agent always
    creates an `E1..E5` evidence row per metric name regardless of whether
    the configured `service` matches the SPE's real data (Milestone 7 --
    "no data points found" is still a real, citable Evidence row), so "E1"
    reliably exists for at least the metrics branch across every test
    scenario. This, in turn, is what lets the RCA branch below always find
    at least one real, citable evidence label in its own prompt -- rather
    than hard-coding a guessed "RE_n" label (which shifts depending on how
    much real evidence the logs/deployment branches happened to retrieve),
    it reads whichever "[RE_n]" labels actually appear in its own prompt
    and cites the first one, exactly like a careful real model would. The
    verification branch (Milestone 10) does the same for "[V_n]" labels --
    `build_verification_package` always creates exactly 6 observation rows
    regardless of service match, so a "V1" citation is always available.
    The action-planning branch (Milestone 11) only ever calls the LLM when
    verification was CONFIRMED (see app.agents.action_planner -- a
    non-CONFIRMED verification short-circuits to a deterministic escalation
    with no LLM call at all), so this fixture's `VerificationContent`
    branch above already guarantees an `ActionPlanContent` call happens on
    the agreement path. The Final Report agent (Milestone 13) always calls
    the LLM on any non-terminal-failure path (its narrative is the only
    thing it ever asks the model for -- see app.agents.report), so a
    `ReportContent` branch is needed here too.
    """

    def __init__(
        self, *, service: str = "checkout-service", finding_confidence: float = 0.9, **kwargs: object
    ) -> None:
        super().__init__(**kwargs)
        self._service = service
        self._finding_confidence = finding_confidence

    def generate_structured(self, prompt: str, schema: type, *, system_prompt: str | None = None):  # noqa: ANN201
        if self.next_data is None and self.next_error is None:
            if schema is TriageResult:
                self.next_data = TriageResult(
                    severity=Severity.HIGH,
                    affected_service=self._service,
                    summary="coherent test-fixture triage summary",
                    suspected_impact="coherent test-fixture suspected impact",
                    investigation_plan=["logs", "metrics", "deployment"],
                    confidence=0.8,
                    reasoning_summary="coherent test-fixture reasoning",
                )
            elif schema is FindingContent:
                self.next_data = FindingContent(
                    summary="coherent test-fixture finding summary",
                    confidence=self._finding_confidence,
                    evidence_refs=["E1"],
                    reasoning_summary="coherent test-fixture reasoning",
                )
            elif schema is RCAResultContent:
                cited = re.findall(r"\[(RE\d+)\]", prompt)[:1]
                self.next_data = RCAResultContent(
                    hypotheses=[
                        RCAHypothesisContent(
                            description="coherent test-fixture hypothesis",
                            confidence=self._finding_confidence,
                            supporting_evidence_refs=cited,
                            contradicting_evidence_refs=[],
                            reasoning_summary="coherent test-fixture rca reasoning",
                            assumptions=[],
                        )
                    ],
                    unresolved_questions=[],
                    overall_confidence=self._finding_confidence,
                    disagreement=False,
                )
            elif schema is VerificationContent:
                cited = re.findall(r"\[(V\d+)\]", prompt)[:1]
                self.next_data = VerificationContent(
                    status=VerificationStatus.CONFIRMED,
                    supporting_evidence_refs=cited,
                    contradicting_evidence_refs=[],
                    confidence=self._finding_confidence,
                    reasoning_summary="coherent test-fixture verification reasoning",
                    unresolved_questions=[],
                )
            elif schema is ActionPlanContent:
                self.next_data = ActionPlanContent(
                    action="coherent test-fixture recommended action",
                    rationale="coherent test-fixture rationale",
                    risk_level=RiskLevel.LOW,
                    expected_impact="coherent test-fixture expected impact",
                    rollback_plan="coherent test-fixture rollback plan",
                    confidence=self._finding_confidence,
                )
            elif schema is ReportContent:
                self.next_data = ReportContent(narrative="coherent test-fixture incident report narrative")
        return super().generate_structured(prompt, schema, system_prompt=system_prompt)


@pytest.fixture
def coherent_provider() -> Callable[..., MockProvider]:
    """Factory fixture: `coherent_provider(finding_confidence=0.9, service="...")`
    returns a `_CoherentMockProvider` -- see its docstring."""
    return _CoherentMockProvider
