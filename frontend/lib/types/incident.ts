/**
 * Domain types mirroring the backend's real Pydantic/DB shapes
 * (backend/app/agents/*.py, backend/app/db/models.py) as closely as
 * reasonable in TypeScript. Demo Replay data (lib/demo/) and the Phase 2
 * API client (lib/api/) both produce these exact shapes, so components
 * never need to know whether they're rendering demo or live data.
 */

import type {
  AgentId,
  AgentStatus,
  ApprovalDecisionStatus,
  WorkflowStageId,
  WorkflowStatus,
} from "./workflow";

export type Severity = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
export type RiskLevel = "SAFE" | "LOW" | "MEDIUM" | "HIGH";
export type VerificationStatusValue = "CONFIRMED" | "REJECTED" | "INCONCLUSIVE";
export type InvestigationSource = "logs" | "metrics" | "deployment";

export interface TriageResult {
  severity: Severity;
  affectedService: string;
  summary: string;
  suspectedImpact: string;
  investigationPlan: string[];
  confidence: number;
  reasoningSummary: string;
}

export interface Finding {
  source: InvestigationSource;
  summary: string;
  confidence: number;
  evidenceRefs: string[];
  reasoningSummary: string;
}

export interface RCAHypothesis {
  hypothesisId: string;
  description: string;
  confidence: number;
  reasoningSummary: string;
  assumptions: string[];
  supportingEvidenceIds: string[];
  contradictingEvidenceIds: string[];
  /** UI-only derived flag: does this hypothesis match verificationResult.hypothesisId? */
  preferred?: boolean;
}

export interface VerificationResult {
  hypothesisId: string | null;
  status: VerificationStatusValue;
  confirmed: boolean;
  unresolved: boolean;
  confidence: number;
  supportingEvidenceIds: string[];
  contradictingEvidenceIds: string[];
  observationIds: string[];
  reasoningSummary: string;
  unresolvedQuestions: string[];
  summary: string;
}

export interface RecommendedAction {
  actionId: string;
  action: string;
  rationale: string;
  riskLevel: RiskLevel;
  expectedImpact: string;
  rollbackPlan: string;
  requiresHumanApproval: boolean;
  confidence: number;
}

export interface ApprovalRecord {
  approvalId: string | null;
  decision: ApprovalDecisionStatus;
  decidedAt: string | null;
  rejectionReason: string | null;
}

export interface IncidentReport {
  reportId: string | null;
  narrative: string;
  generatedAt: string | null;
}

/** One entry in the evidence chain (Deployment -> Metrics -> Logs ->
 * Verification), as shown in the Evidence panel. `id` traces back to a
 * real persisted Evidence row in live mode. */
export interface EvidenceItem {
  id: string;
  source: InvestigationSource | "verification";
  label: string;
  detail: string;
  timestamp: string | null;
}

export interface AgentExecutionSummary {
  agent: AgentId | "human_approval";
  status: AgentStatus;
  toolCallCount: number;
  evidenceCount: number;
}

/** The single object the War Room renders from — produced by either the
 * demo engine (lib/demo/engine.ts) or the Phase 2 API client
 * (lib/api/client.ts). This is the frontend's equivalent of
 * IncidentState, deliberately flattened for rendering, not a copy of
 * backend persistence. */
export interface IncidentSnapshot {
  incidentId: string;
  service: string;
  severity: Severity;
  raisedAt: string;

  workflowStatus: WorkflowStatus;
  activeStage: WorkflowStageId | null;
  stageStatus: Record<WorkflowStageId, AgentStatus>;

  triage: TriageResult | null;
  findings: Partial<Record<InvestigationSource, Finding>>;
  hypotheses: RCAHypothesis[];
  overallConfidence: number | null;
  verification: VerificationResult | null;
  recommendedAction: RecommendedAction | null;
  approval: ApprovalRecord | null;
  report: IncidentReport | null;

  evidenceChain: EvidenceItem[];
  agentExecutions: AgentExecutionSummary[];

  /** True only for Demo Replay data. Never true for a real API response. */
  isDemo: boolean;
}
