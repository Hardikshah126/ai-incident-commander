"""The smallest checkpoint mechanism that satisfies "the graph should be
able to resume from persisted workflow state" (docs/ROADMAP.md Milestone
5) without introducing new infrastructure: LangGraph's in-memory
checkpointer. Process-local only -- does not survive a restart. Redis-
backed checkpointing (docs/ARCHITECTURE.md §5) is explicitly deferred; see
docs/DECISIONS.md ADR-020.
"""

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from app.agents import action_planner as _action_planner
from app.agents import finding as _finding
from app.agents import rca as _rca
from app.agents import report as _report
from app.agents import triage as _triage
from app.agents import verification as _verification
from app.db import models as _db_models
from app.graph import state as _state
from app.services import approval_service as _approval_service

# Every custom type that can appear in IncidentState -- explicit, not
# `allowed_msgpack_modules=True` (which still warns "this will be blocked
# in a future version" on every unregistered type; passing the exact
# allowlist is the only way to make (de)serializing our own state silent
# and future-proof). Update this set whenever a new type is added to
# IncidentState or to a real agent's structured result type.
_ALLOWED_STATE_TYPES = (
    {
        (_state.__name__, name)
        for name in (
            "WorkflowStatus",
            "BranchStatus",
            "ApprovalStatus",
            "BranchResult",
            "IncidentState",
        )
    }
    | {(_triage.__name__, name) for name in ("Severity", "TriageResult")}
    | {(_finding.__name__, name) for name in ("Finding", "FindingContent")}
    | {(_rca.__name__, name) for name in ("RCAHypothesis",)}
    | {(_verification.__name__, name) for name in ("VerificationResult", "VerificationStatus")}
    | {(_action_planner.__name__, name) for name in ("RecommendedActionResult",)}
    | {(_approval_service.__name__, name) for name in ("ApprovalDecisionRequest",)}
    | {(_report.__name__, name) for name in ("IncidentReportResult",)}
    # RiskLevel/ApprovalDecision are reused directly from app.db.models (no
    # domain-level duplicate needed -- unlike VerificationOutcome, they map
    # 1:1 with no lossy conversion, see docs/DECISIONS.md ADR-026/ADR-027)
    # and are embedded directly in RecommendedActionResult/
    # ApprovalDecisionRequest, so they need their own entries here too,
    # keyed by their real module rather than the agent/service module that
    # uses them.
    | {(_db_models.__name__, name) for name in ("RiskLevel", "ApprovalDecision")}
)


def new_checkpointer() -> InMemorySaver:
    """An InMemorySaver configured to (de)serialize this module's own
    Pydantic/enum types without warnings."""
    return InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=_ALLOWED_STATE_TYPES))
