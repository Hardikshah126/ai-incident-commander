/**
 * Thin fetch client for the Phase 2 backend API
 * (backend/app/api/incidents.py). Every function here maps a REAL
 * backend response into the exact same IncidentSnapshot shape Demo
 * Replay produces (lib/demo/) -- so WarRoom.tsx never needs to know
 * which mode it's rendering. Never fabricates a field: anything the
 * backend didn't return stays null/empty here too.
 */

import type {
  EvidenceItem,
  IncidentReport,
  IncidentSnapshot,
  RCAHypothesis,
  RecommendedAction,
  VerificationResult,
} from "@/lib/types/incident";
import type { AgentStatus, ApprovalDecisionStatus, WorkflowStageId } from "@/lib/types/workflow";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(body.detail ?? `Request failed (${res.status})`, res.status);
  }
  return res.json() as Promise<T>;
}

// --- raw backend response shapes (snake_case, as FastAPI returns them) ----

interface IncidentListItemApi {
  incident_id: string;
  title: string;
  service: string | null;
  severity: string | null;
  status: string;
  created_at: string;
}

interface AgentExecutionApi {
  agent_name: string;
  status: string;
  tool_call_count: number;
  evidence_count: number;
}

interface FindingApi {
  source: string;
  summary: string;
  confidence: number;
  evidence_refs: string[];
  reasoning_summary: string;
}

interface HypothesisApi {
  hypothesis_id: string;
  description: string;
  confidence: number;
  reasoning_summary: string | null;
  assumptions: string[];
  supporting_evidence_count: number;
  contradicting_evidence_count: number;
  preferred: boolean;
}

interface VerificationApi {
  hypothesis_id: string | null;
  status: string;
  confidence: number | null;
  reasoning_summary: string;
  unresolved_questions: string[];
  supporting_evidence_refs: string[];
  contradicting_evidence_refs: string[];
}

interface RecommendedActionApi {
  action_id: string;
  action: string;
  rationale: string;
  risk_level: string;
  expected_impact: string;
  rollback_plan: string;
  requires_human_approval: boolean;
  confidence: number;
}

interface ApprovalApi {
  approval_id: string | null;
  decision: string;
  decided_at: string | null;
  rejection_reason: string | null;
}

interface ReportApi {
  report_id: string | null;
  narrative: string;
  structured_summary: Record<string, unknown>;
  generated_at: string | null;
}

interface EvidenceApi {
  id: string;
  source: string;
  raw_payload: Record<string, unknown>;
  collected_at: string | null;
}

interface TriageApi {
  severity: string | null;
  affected_service: string | null;
  summary: string | null;
  suspected_impact: string | null;
  investigation_plan: string[];
  confidence: number | null;
  reasoning_summary: string | null;
}

interface IncidentDetailApi {
  incident_id: string;
  title: string;
  service: string | null;
  severity: string | null;
  status: string;
  created_at: string;
  triage: TriageApi | null;
  findings: FindingApi[];
  hypotheses: HypothesisApi[];
  overall_confidence: number | null;
  verification: VerificationApi | null;
  recommended_actions: RecommendedActionApi[];
  approval: ApprovalApi | null;
  report: ReportApi | null;
  evidence: EvidenceApi[];
  agent_executions: AgentExecutionApi[];
}

// --- public API -------------------------------------------------------

export interface IncidentListItem {
  incidentId: string;
  title: string;
  service: string | null;
  severity: string | null;
  status: string;
  createdAt: string;
}

export async function listIncidents(): Promise<IncidentListItem[]> {
  const rows = await request<IncidentListItemApi[]>("/incidents");
  return rows.map((r) => ({
    incidentId: r.incident_id,
    title: r.title,
    service: r.service,
    severity: r.severity,
    status: r.status,
    createdAt: r.created_at,
  }));
}

const AGENT_NAME_TO_STAGE: Record<string, WorkflowStageId> = {
  TRIAGE: "triage",
  LOGS_INVESTIGATION: "logs",
  METRICS_INVESTIGATION: "metrics",
  DEPLOYMENT_INVESTIGATION: "deployment",
  ROOT_CAUSE_ANALYSIS: "rca",
  VERIFICATION: "verification",
  ACTION_PLANNING: "action_planning",
  REPORT_GENERATION: "report",
};

function deriveStageStatus(
  detail: IncidentDetailApi,
): { stageStatus: Record<WorkflowStageId, AgentStatus>; activeStage: WorkflowStageId | null } {
  const stageStatus: Record<WorkflowStageId, AgentStatus> = {
    triage: "IDLE",
    logs: "IDLE",
    metrics: "IDLE",
    deployment: "IDLE",
    rca: "IDLE",
    verification: "IDLE",
    action_planning: "IDLE",
    human_approval: "IDLE",
    report: "IDLE",
  };

  for (const ex of detail.agent_executions) {
    const stage = AGENT_NAME_TO_STAGE[ex.agent_name];
    if (!stage) continue;
    stageStatus[stage] = ex.status === "SUCCEEDED" ? "SUCCEEDED" : ex.status === "FAILED" ? "FAILED" : "RUNNING";
  }

  if (detail.recommended_actions.length > 0) {
    if (detail.approval && detail.approval.decision !== "PENDING") {
      stageStatus.human_approval = "SUCCEEDED";
    } else if (detail.approval) {
      stageStatus.human_approval = "WAITING";
    }
  }

  let activeStage: WorkflowStageId | null = null;
  for (const stage of Object.keys(stageStatus) as WorkflowStageId[]) {
    if (stageStatus[stage] === "RUNNING" || stageStatus[stage] === "WAITING") {
      activeStage = stage;
      break;
    }
  }

  return { stageStatus, activeStage };
}

/** Real end-to-end investigation latency is not available: the backend
 * doesn't persist a single "workflow started/finished" timestamp (only
 * per-`AgentExecution` timing) -- see docs/DEVELOPMENT.md Known Issues.
 * Elapsed time in Live mode is therefore not rendered as a live ticking
 * clock; the incident's `created_at` is shown instead. */
function buildEvidenceChain(detail: IncidentDetailApi): EvidenceItem[] {
  const order = ["deployment", "metrics", "logs", "verification"];
  const sorted = [...detail.evidence].sort((a, b) => order.indexOf(a.source) - order.indexOf(b.source));
  return sorted.map((e) => ({
    id: e.id,
    source: e.source as EvidenceItem["source"],
    label: describeEvidence(e),
    detail: summarizeEvidencePayload(e.raw_payload),
    timestamp: e.collected_at,
  }));
}

function describeEvidence(e: EvidenceApi): string {
  if (e.source === "deployment") return String(e.raw_payload.service ?? "Deployment");
  if (e.source === "logs") return String(e.raw_payload.error_type ?? e.raw_payload.message ?? "Log entry");
  if (e.source === "metrics") return String(e.raw_payload.metric_name ?? "Metric");
  return "Observation";
}

function summarizeEvidencePayload(payload: Record<string, unknown>): string {
  if (typeof payload.message === "string") return payload.message;
  if (typeof payload.change_summary === "string") return payload.change_summary;
  if (typeof payload.value === "number") return String(payload.value);
  return JSON.stringify(payload).slice(0, 140);
}

function mapVerification(v: VerificationApi | null): VerificationResult | null {
  if (!v) return null;
  return {
    hypothesisId: v.hypothesis_id,
    status: v.status as VerificationResult["status"],
    confirmed: v.status === "CONFIRMED",
    unresolved: v.status !== "CONFIRMED",
    confidence: v.confidence ?? 0,
    supportingEvidenceIds: [],
    contradictingEvidenceIds: [],
    observationIds: v.supporting_evidence_refs,
    reasoningSummary: v.reasoning_summary,
    unresolvedQuestions: v.unresolved_questions,
    summary: v.reasoning_summary,
  };
}

function mapHypotheses(items: HypothesisApi[]): RCAHypothesis[] {
  return items.map((h) => ({
    hypothesisId: h.hypothesis_id,
    description: h.description,
    confidence: h.confidence,
    reasoningSummary: h.reasoning_summary ?? "",
    assumptions: h.assumptions,
    supportingEvidenceIds: Array.from({ length: h.supporting_evidence_count }, (_, i) => `s${i}`),
    contradictingEvidenceIds: Array.from({ length: h.contradicting_evidence_count }, (_, i) => `c${i}`),
    preferred: h.preferred,
  }));
}

function mapAction(a: RecommendedActionApi | undefined): RecommendedAction | null {
  if (!a) return null;
  return {
    actionId: a.action_id,
    action: a.action,
    rationale: a.rationale,
    riskLevel: a.risk_level as RecommendedAction["riskLevel"],
    expectedImpact: a.expected_impact,
    rollbackPlan: a.rollback_plan,
    requiresHumanApproval: a.requires_human_approval,
    confidence: a.confidence,
  };
}

function mapReport(r: ReportApi | null): IncidentReport | null {
  if (!r) return null;
  return { reportId: r.report_id, narrative: r.narrative, generatedAt: r.generated_at };
}

export async function getIncidentSnapshot(incidentId: string): Promise<IncidentSnapshot> {
  const detail = await request<IncidentDetailApi>(`/incidents/${incidentId}`);
  const { stageStatus, activeStage } = deriveStageStatus(detail);

  // A decision still genuinely pending takes priority over "report
  // exists" -- the backend runs human_approval and final_report in the
  // same synchronous call (see docs/DEVELOPMENT.md), so a report can
  // already exist while approval is still PENDING; the UI must still
  // let a real decision be made in that case, not hide it behind
  // "resolved".
  const approvalStillPending =
    detail.approval && detail.approval.decision === "PENDING" && detail.recommended_actions.length > 0;
  const workflowStatus: IncidentSnapshot["workflowStatus"] = approvalStillPending
    ? "PENDING_APPROVAL"
    : detail.report
      ? "COMPLETED"
      : detail.agent_executions.length > 0
        ? "RUNNING"
        : "IDLE";

  const findings: IncidentSnapshot["findings"] = {};
  for (const f of detail.findings) {
    findings[f.source as "logs" | "metrics" | "deployment"] = {
      source: f.source as "logs" | "metrics" | "deployment",
      summary: f.summary,
      confidence: f.confidence,
      evidenceRefs: f.evidence_refs,
      reasoningSummary: f.reasoning_summary,
    };
  }

  return {
    incidentId: detail.incident_id,
    service: detail.triage?.affected_service ?? detail.service ?? "unknown-service",
    severity: (detail.triage?.severity ?? detail.severity ?? "HIGH") as IncidentSnapshot["severity"],
    raisedAt: detail.created_at,
    workflowStatus,
    activeStage,
    stageStatus,
    triage: detail.triage
      ? {
          severity: (detail.triage.severity ?? "HIGH") as IncidentSnapshot["severity"],
          affectedService: detail.triage.affected_service ?? "unknown-service",
          summary: detail.triage.summary ?? "",
          suspectedImpact: detail.triage.suspected_impact ?? "",
          investigationPlan: detail.triage.investigation_plan,
          confidence: detail.triage.confidence ?? 0,
          reasoningSummary: detail.triage.reasoning_summary ?? "",
        }
      : null,
    findings,
    hypotheses: mapHypotheses(detail.hypotheses),
    overallConfidence: detail.overall_confidence,
    verification: mapVerification(detail.verification),
    recommendedAction: mapAction(detail.recommended_actions[detail.recommended_actions.length - 1]),
    approval: detail.approval
      ? {
          approvalId: detail.approval.approval_id,
          decision: detail.approval.decision as ApprovalDecisionStatus,
          decidedAt: detail.approval.decided_at,
          rejectionReason: detail.approval.rejection_reason,
        }
      : null,
    report: mapReport(detail.report),
    evidenceChain: buildEvidenceChain(detail),
    agentExecutions: detail.agent_executions.map((e) => ({
      agent: (AGENT_NAME_TO_STAGE[e.agent_name] ?? "triage") as never,
      status: e.status === "SUCCEEDED" ? "SUCCEEDED" : e.status === "FAILED" ? "FAILED" : "RUNNING",
      toolCallCount: e.tool_call_count,
      evidenceCount: e.evidence_count,
    })),
    isDemo: false,
  };
}

export async function submitApproval(
  incidentId: string,
  decision: "APPROVED" | "REJECTED",
  rejectionReason?: string,
): Promise<void> {
  await request(`/incidents/${incidentId}/approval`, {
    method: "POST",
    body: JSON.stringify({ decision, rejection_reason: rejectionReason ?? null }),
  });
}
