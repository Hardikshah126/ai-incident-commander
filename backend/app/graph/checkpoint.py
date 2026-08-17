"""The smallest checkpoint mechanism that satisfies "the graph should be
able to resume from persisted workflow state" (docs/ROADMAP.md Milestone
5) without introducing new infrastructure: LangGraph's in-memory
checkpointer. Process-local only -- does not survive a restart. Redis-
backed checkpointing (docs/ARCHITECTURE.md §5) is explicitly deferred; see
docs/DECISIONS.md ADR-020.
"""

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from app.graph import state as _state

# Every custom type that can appear in IncidentState -- explicit, not
# `allowed_msgpack_modules=True` (which still warns "this will be blocked
# in a future version" on every unregistered type; passing the exact
# allowlist is the only way to make (de)serializing our own state silent
# and future-proof).
_STATE_MODULE = _state.__name__
_ALLOWED_STATE_TYPES = {
    (_STATE_MODULE, name)
    for name in (
        "WorkflowStatus",
        "BranchStatus",
        "ApprovalStatus",
        "IncidentContextStub",
        "FindingStub",
        "BranchResult",
        "HypothesisStub",
        "VerificationResultStub",
        "ActionStub",
        "ReportStub",
        "IncidentState",
    )
}


def new_checkpointer() -> InMemorySaver:
    """An InMemorySaver configured to (de)serialize this module's own
    Pydantic/enum types without warnings."""
    return InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=_ALLOWED_STATE_TYPES))
