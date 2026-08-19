/**
 * Frontend workflow state model. This is a UI-facing view over the
 * backend's real enums/state (backend/app/graph/state.py,
 * backend/app/db/models.py) — it does not duplicate backend business
 * logic; it only names the states the UI needs to render.
 */

/** One of the 8 real AI agents. Human Approval is a workflow stage, not
 * an agent — see WorkflowStageId below. */
export type AgentId =
  | "triage"
  | "logs"
  | "metrics"
  | "deployment"
  | "rca"
  | "verification"
  | "action_planning"
  | "report";

/** Every stage the War Room visualizes, in pipeline order. Mirrors the
 * real graph topology (backend/app/graph/graph.py) exactly: triage ->
 * {logs, metrics, deployment} -> rca -> verification -> action_planning
 * -> human_approval -> report. */
export type WorkflowStageId = AgentId | "human_approval";

export const AGENT_IDS: AgentId[] = [
  "triage",
  "logs",
  "metrics",
  "deployment",
  "rca",
  "verification",
  "action_planning",
  "report",
];

/** Per-station visual state, driven by the actual investigation
 * workflow (demo replay or real backend state), never decorative. */
export type AgentStatus = "IDLE" | "WAITING" | "RUNNING" | "SUCCEEDED" | "FAILED";

/** Mirrors app.services.approval_service / app.graph.state.ApprovalStatus. */
export type ApprovalDecisionStatus = "PENDING" | "APPROVED" | "REJECTED";

/** Overall room/workflow status. */
export type WorkflowStatus =
  | "IDLE"
  | "RUNNING"
  | "PENDING_APPROVAL"
  | "COMPLETED"
  | "FAILED";

export const STAGE_LABELS: Record<WorkflowStageId, string> = {
  triage: "Triage",
  logs: "Logs Investigation",
  metrics: "Metrics Investigation",
  deployment: "Deployment Investigation",
  rca: "Root Cause Analysis",
  verification: "Verification",
  action_planning: "Action Planning",
  human_approval: "Human Approval",
  report: "Report Generation",
};

export const STAGE_ROLES: Record<WorkflowStageId, string> = {
  triage: "Classifies severity and affected service from the raw trigger.",
  logs: "Investigates production logs for correlated failures.",
  metrics: "Investigates request, latency, error, and DB metrics.",
  deployment: "Investigates recent deployments for temporal correlation.",
  rca: "Synthesizes findings into competing root-cause hypotheses.",
  verification: "Independently re-tests the leading hypothesis against fresh evidence.",
  action_planning: "Recommends one risk-tagged remediation for a confirmed cause.",
  human_approval: "A human decides whether the recommended action is approved.",
  report: "Generates the final incident narrative and structured record.",
};
