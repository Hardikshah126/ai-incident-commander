/**
 * The Demo Replay script: an ordered list of steps that transition the
 * War Room through the real graph topology (triage -> parallel
 * investigation -> rca -> verification -> action_planning ->
 * human_approval -> report), each step producing a patch over the
 * previous IncidentSnapshot. Data revealed at each step comes from
 * lib/demo/scenario.ts, never invented inline.
 */

import type { AgentStatus, WorkflowStageId } from "@/lib/types/workflow";
import type { IncidentSnapshot } from "@/lib/types/incident";
import {
  buildDemoReportNarrative,
  DEMO_ACTION,
  DEMO_DEPLOYMENT,
  DEMO_FINDINGS,
  DEMO_HYPOTHESES,
  DEMO_INCIDENT_ID,
  DEMO_SERVICE,
  DEMO_VERIFICATION,
} from "./scenario";

const STAGE_ORDER: WorkflowStageId[] = [
  "triage",
  "logs",
  "metrics",
  "deployment",
  "rca",
  "verification",
  "action_planning",
  "human_approval",
  "report",
];

function idleStageStatus(): Record<WorkflowStageId, AgentStatus> {
  const entries = STAGE_ORDER.map((s) => [s, "IDLE"] as const);
  return Object.fromEntries(entries) as Record<WorkflowStageId, AgentStatus>;
}

export function createInitialSnapshot(): IncidentSnapshot {
  return {
    incidentId: DEMO_INCIDENT_ID,
    service: DEMO_SERVICE,
    severity: "HIGH",
    raisedAt: new Date().toISOString(),
    workflowStatus: "IDLE",
    activeStage: null,
    stageStatus: idleStageStatus(),
    triage: null,
    findings: {},
    hypotheses: [],
    overallConfidence: null,
    verification: null,
    recommendedAction: null,
    approval: null,
    report: null,
    evidenceChain: [],
    agentExecutions: [],
    isDemo: true,
  };
}

export interface DemoStep {
  id: string;
  /** Base delay (ms, at 1x speed) to wait before this step applies. */
  delayMs: number;
  apply: (prev: IncidentSnapshot) => IncidentSnapshot;
  /** When true, the engine pauses after this step and waits for an
   * explicit approve/reject call rather than auto-advancing. */
  pauseForApproval?: boolean;
}

function setStage(
  snapshot: IncidentSnapshot,
  stage: WorkflowStageId,
  status: AgentStatus,
  activeStage: WorkflowStageId | null = stage,
): IncidentSnapshot {
  return {
    ...snapshot,
    activeStage,
    stageStatus: { ...snapshot.stageStatus, [stage]: status },
  };
}

export const DEMO_STEPS: DemoStep[] = [
  {
    id: "start",
    delayMs: 400,
    apply: (s) => ({ ...s, workflowStatus: "RUNNING" }),
  },
  {
    id: "triage-running",
    delayMs: 600,
    apply: (s) => setStage(s, "triage", "RUNNING"),
  },
  {
    id: "triage-done",
    delayMs: 1600,
    apply: (s) =>
      setStage(
        {
          ...s,
          triage: {
            severity: "HIGH",
            affectedService: DEMO_SERVICE,
            summary: `Elevated latency and error rate reported for ${DEMO_SERVICE}.`,
            suspectedImpact: "Candidate search requests are timing out or failing for end users.",
            investigationPlan: ["logs", "metrics", "deployment"],
            confidence: 0.85,
            reasoningSummary:
              "Multiple degraded signals reported simultaneously for one service warrants a full investigation.",
          },
        },
        "triage",
        "SUCCEEDED",
        null,
      ),
  },
  {
    id: "investigation-running",
    delayMs: 500,
    apply: (s) => ({
      ...s,
      activeStage: "logs",
      stageStatus: { ...s.stageStatus, logs: "RUNNING", metrics: "RUNNING", deployment: "RUNNING" },
    }),
  },
  {
    id: "deployment-done",
    delayMs: 1400,
    apply: (s) =>
      setStage(
        {
          ...s,
          findings: {
            ...s.findings,
            deployment: {
              source: "deployment",
              summary: DEMO_FINDINGS.deployment.summary,
              confidence: DEMO_FINDINGS.deployment.confidence,
              evidenceRefs: ["E1"],
              reasoningSummary: DEMO_FINDINGS.deployment.reasoningSummary,
            },
          },
          evidenceChain: [
            ...s.evidenceChain,
            {
              id: "demo-ev-deploy-1",
              source: "deployment",
              label: `${DEMO_SERVICE} ${DEMO_DEPLOYMENT.timestamp}`,
              detail: DEMO_DEPLOYMENT.changeSummary,
              timestamp: DEMO_DEPLOYMENT.timestamp,
            },
          ],
        },
        "deployment",
        "SUCCEEDED",
        "metrics",
      ),
  },
  {
    id: "metrics-done",
    delayMs: 1600,
    apply: (s) =>
      setStage(
        {
          ...s,
          findings: {
            ...s.findings,
            metrics: {
              source: "metrics",
              summary: DEMO_FINDINGS.metrics.summary,
              confidence: DEMO_FINDINGS.metrics.confidence,
              evidenceRefs: ["E2", "E3", "E4", "E5"],
              reasoningSummary: DEMO_FINDINGS.metrics.reasoningSummary,
            },
          },
          evidenceChain: [
            ...s.evidenceChain,
            {
              id: "demo-ev-metrics-1",
              source: "metrics",
              label: "DB connection utilization",
              detail: "20.1% → 95.7%",
              timestamp: null,
            },
            {
              id: "demo-ev-metrics-2",
              source: "metrics",
              label: "P99 latency",
              detail: "209ms → 2270ms",
              timestamp: null,
            },
          ],
        },
        "metrics",
        "SUCCEEDED",
        "logs",
      ),
  },
  {
    id: "logs-done",
    delayMs: 1600,
    apply: (s) =>
      setStage(
        {
          ...s,
          findings: {
            ...s.findings,
            logs: {
              source: "logs",
              summary: DEMO_FINDINGS.logs.summary,
              confidence: DEMO_FINDINGS.logs.confidence,
              evidenceRefs: ["E6"],
              reasoningSummary: DEMO_FINDINGS.logs.reasoningSummary,
            },
          },
          evidenceChain: [
            ...s.evidenceChain,
            {
              id: "demo-ev-logs-1",
              source: "logs",
              label: "ConnectionPoolExhaustedError",
              detail: "no available connections in the database pool",
              timestamp: null,
            },
          ],
        },
        "logs",
        "SUCCEEDED",
        "rca",
      ),
  },
  {
    id: "rca-running",
    delayMs: 600,
    apply: (s) => setStage(s, "rca", "RUNNING"),
  },
  {
    id: "rca-done",
    delayMs: 1800,
    apply: (s) =>
      setStage(
        {
          ...s,
          hypotheses: DEMO_HYPOTHESES.map((h) => ({
            hypothesisId: h.hypothesisId,
            description: h.description,
            confidence: h.confidence,
            reasoningSummary: h.reasoningSummary,
            assumptions: [],
            supportingEvidenceIds: Array.from({ length: h.supportingEvidenceCount }, (_, i) => `E${i + 1}`),
            contradictingEvidenceIds: Array.from({ length: h.contradictingEvidenceCount }, (_, i) => `C${i + 1}`),
          })),
          overallConfidence: DEMO_HYPOTHESES[0].confidence,
        },
        "rca",
        "SUCCEEDED",
        "verification",
      ),
  },
  {
    id: "verification-running",
    delayMs: 600,
    apply: (s) => setStage(s, "verification", "RUNNING"),
  },
  {
    id: "verification-done",
    delayMs: 1800,
    apply: (s) =>
      setStage(
        {
          ...s,
          hypotheses: s.hypotheses.map((h) => ({ ...h, preferred: h.hypothesisId === "demo-hyp-1" })),
          verification: {
            hypothesisId: "demo-hyp-1",
            status: DEMO_VERIFICATION.status,
            confirmed: true,
            unresolved: false,
            confidence: DEMO_VERIFICATION.confidence,
            supportingEvidenceIds: ["E1", "E2", "E3", "E4"],
            contradictingEvidenceIds: [],
            observationIds: ["V1", "V2", "V3", "V4", "V5", "V6"],
            reasoningSummary: DEMO_VERIFICATION.reasoningSummary,
            unresolvedQuestions: [],
            summary: DEMO_VERIFICATION.summary,
          },
          evidenceChain: [
            ...s.evidenceChain,
            {
              id: "demo-ev-verify-1",
              source: "verification",
              label: "Verification",
              detail: DEMO_VERIFICATION.summary,
              timestamp: null,
            },
          ],
        },
        "verification",
        "SUCCEEDED",
        "action_planning",
      ),
  },
  {
    id: "action-running",
    delayMs: 600,
    apply: (s) => setStage(s, "action_planning", "RUNNING"),
  },
  {
    id: "action-done",
    delayMs: 1400,
    apply: (s) =>
      setStage(
        {
          ...s,
          recommendedAction: {
            actionId: "demo-action-1",
            action: DEMO_ACTION.action,
            rationale: DEMO_ACTION.rationale,
            riskLevel: DEMO_ACTION.riskLevel,
            expectedImpact: DEMO_ACTION.expectedImpact,
            rollbackPlan: DEMO_ACTION.rollbackPlan,
            requiresHumanApproval: DEMO_ACTION.requiresHumanApproval,
            confidence: DEMO_ACTION.confidence,
          },
        },
        "action_planning",
        "SUCCEEDED",
        "human_approval",
      ),
  },
  {
    id: "await-approval",
    delayMs: 500,
    pauseForApproval: true,
    apply: (s) =>
      setStage(
        { ...s, workflowStatus: "PENDING_APPROVAL", approval: { approvalId: null, decision: "PENDING", decidedAt: null, rejectionReason: null } },
        "human_approval",
        "WAITING",
      ),
  },
  {
    id: "report-running",
    delayMs: 500,
    apply: (s) => setStage({ ...s, workflowStatus: "RUNNING" }, "report", "RUNNING"),
  },
  {
    id: "report-done",
    delayMs: 1600,
    apply: (s) =>
      setStage(
        {
          ...s,
          workflowStatus: "COMPLETED",
          report: {
            reportId: "demo-report-1",
            narrative: buildDemoReportNarrative(
              s.approval?.decision === "REJECTED" ? "REJECTED" : "APPROVED",
              s.approval?.rejectionReason,
            ),
            generatedAt: new Date().toISOString(),
          },
        },
        "report",
        "SUCCEEDED",
        null,
      ),
  },
];
