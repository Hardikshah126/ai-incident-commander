import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AgentExecution, AgentName, ExecutionStatus, ToolCall


class AgentExecutionRepository:
    """Data access for `agent_executions` and their `tool_calls`."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_execution(
        self,
        *,
        incident_id: uuid.UUID,
        agent_name: AgentName,
        status: ExecutionStatus = ExecutionStatus.RUNNING,
    ) -> AgentExecution:
        execution = AgentExecution(incident_id=incident_id, agent_name=agent_name, status=status)
        self._session.add(execution)
        self._session.flush()
        return execution

    def mark_succeeded(self, execution_id: uuid.UUID) -> AgentExecution | None:
        execution = self.get(execution_id)
        if execution is None:
            return None
        execution.status = ExecutionStatus.SUCCEEDED
        execution.finished_at = datetime.now(timezone.utc)
        self._session.flush()
        return execution

    def mark_failed(self, execution_id: uuid.UUID, error_message: str) -> AgentExecution | None:
        execution = self.get(execution_id)
        if execution is None:
            return None
        execution.status = ExecutionStatus.FAILED
        execution.finished_at = datetime.now(timezone.utc)
        execution.error_message = error_message
        self._session.flush()
        return execution

    def get(self, execution_id: uuid.UUID) -> AgentExecution | None:
        return self._session.get(AgentExecution, execution_id)

    def list_for_incident(self, incident_id: uuid.UUID) -> list[AgentExecution]:
        stmt = (
            select(AgentExecution)
            .where(AgentExecution.incident_id == incident_id)
            .order_by(AgentExecution.started_at)
        )
        return list(self._session.execute(stmt).scalars().all())

    def add_tool_call(
        self,
        *,
        agent_execution_id: uuid.UUID,
        tool_name: str,
        input: dict,
        output: dict | None = None,
        duration_ms: int | None = None,
    ) -> ToolCall:
        tool_call = ToolCall(
            agent_execution_id=agent_execution_id,
            tool_name=tool_name,
            input=input,
            output=output,
            duration_ms=duration_ms,
        )
        self._session.add(tool_call)
        self._session.flush()
        return tool_call

    def get_tool_call(self, tool_call_id: uuid.UUID) -> ToolCall | None:
        return self._session.get(ToolCall, tool_call_id)
