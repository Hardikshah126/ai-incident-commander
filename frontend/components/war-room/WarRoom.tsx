"use client";

import { useState } from "react";
import type { IncidentSnapshot } from "@/lib/types/incident";
import type { WorkflowStageId } from "@/lib/types/workflow";
import { WarRoomHeader } from "./WarRoomHeader";
import { AgentStation } from "./AgentStation";
import { WorkflowConnection } from "./WorkflowConnection";
import { AgentDetailPanel } from "./AgentDetailPanel";
import { EvidencePanel } from "./EvidencePanel";
import { HypothesisPanel } from "./HypothesisPanel";
import { ApprovalPanel } from "./ApprovalPanel";
import { FinalReportPanel } from "./FinalReportPanel";
import { Button } from "@/components/ui/button";
import { Layers } from "lucide-react";

function findingSummary(snapshot: IncidentSnapshot, stage: WorkflowStageId): string | null {
  switch (stage) {
    case "triage":
      return snapshot.triage?.summary ?? null;
    case "logs":
      return snapshot.findings.logs?.summary ?? null;
    case "metrics":
      return snapshot.findings.metrics?.summary ?? null;
    case "deployment":
      return snapshot.findings.deployment?.summary ?? null;
    case "rca":
      return snapshot.hypotheses.length
        ? `${snapshot.hypotheses.length} hypotheses generated.`
        : null;
    case "verification":
      return snapshot.verification?.summary ?? null;
    case "action_planning":
      return snapshot.recommendedAction?.action ?? null;
    case "human_approval":
      return snapshot.approval && snapshot.approval.decision !== "PENDING"
        ? `Decision: ${snapshot.approval.decision}`
        : null;
    case "report":
      return snapshot.report ? "Final report generated." : null;
    default:
      return null;
  }
}

/**
 * The primary War Room screen. Takes a fully-formed IncidentSnapshot and
 * a decision handler — it has no idea whether the data came from Demo
 * Replay (lib/demo) or the real backend (lib/api, Phase 2). This is what
 * lets both modes render through the exact same visualization.
 */
export function WarRoom({
  snapshot,
  awaitingApproval,
  onDecide,
  footer,
}: {
  snapshot: IncidentSnapshot;
  awaitingApproval: boolean;
  onDecide: (decision: "APPROVED" | "REJECTED", rejectionReason?: string) => void | Promise<void>;
  footer?: React.ReactNode;
}) {
  const [selectedStage, setSelectedStage] = useState<WorkflowStageId | null>(null);
  const [evidenceOpen, setEvidenceOpen] = useState(false);

  const investigationActive =
    snapshot.stageStatus.logs !== "IDLE" ||
    snapshot.stageStatus.metrics !== "IDLE" ||
    snapshot.stageStatus.deployment !== "IDLE";
  const rcaFeeding = snapshot.stageStatus.rca !== "IDLE";
  const verificationFeeding = snapshot.stageStatus.verification !== "IDLE";
  const approvalReached = snapshot.stageStatus.human_approval !== "IDLE";
  const reportFeeding = snapshot.stageStatus.report !== "IDLE";

  return (
    <div className="flex min-h-full flex-1 flex-col">
      <WarRoomHeader snapshot={snapshot} isDemo={snapshot.isDemo} />

      <main className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-6 px-5 py-8">
        <div className="flex items-center justify-between">
          <p className="text-xs uppercase tracking-widest text-muted-foreground">
            Incident War Room — click any station for details
          </p>
          <Button variant="ghost" size="sm" onClick={() => setEvidenceOpen(true)}>
            <Layers className="h-3.5 w-3.5" /> Evidence Chain ({snapshot.evidenceChain.length})
          </Button>
        </div>

        {/* Row 1 — Triage */}
        <div className="mx-auto w-full max-w-xs">
          <AgentStation
            stage="triage"
            status={snapshot.stageStatus.triage}
            summary={findingSummary(snapshot, "triage")}
            onSelect={() => setSelectedStage("triage")}
            size="lg"
          />
        </div>

        <WorkflowConnection active={investigationActive} label="fan out" />

        {/* Row 2 — parallel investigation */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          {(["logs", "metrics", "deployment"] as const).map((stage) => (
            <AgentStation
              key={stage}
              stage={stage}
              status={snapshot.stageStatus[stage]}
              summary={findingSummary(snapshot, stage)}
              onSelect={() => setSelectedStage(stage)}
            />
          ))}
        </div>

        <WorkflowConnection active={rcaFeeding} label="evidence aggregation" />

        {/* Row 3 — RCA */}
        <div className="mx-auto w-full max-w-xs">
          <AgentStation
            stage="rca"
            status={snapshot.stageStatus.rca}
            summary={findingSummary(snapshot, "rca")}
            onSelect={() => setSelectedStage("rca")}
            size="lg"
          />
        </div>

        {snapshot.hypotheses.length > 0 && (
          <div className="mx-auto w-full max-w-xl">
            <HypothesisPanel hypotheses={snapshot.hypotheses} />
          </div>
        )}

        <WorkflowConnection active={verificationFeeding} label="leading hypothesis" />

        {/* Row 4 — verification + action planning */}
        <div className="mx-auto grid w-full max-w-xl grid-cols-1 gap-4 sm:grid-cols-2">
          <AgentStation
            stage="verification"
            status={snapshot.stageStatus.verification}
            summary={findingSummary(snapshot, "verification")}
            onSelect={() => setSelectedStage("verification")}
          />
          <AgentStation
            stage="action_planning"
            status={snapshot.stageStatus.action_planning}
            summary={findingSummary(snapshot, "action_planning")}
            onSelect={() => setSelectedStage("action_planning")}
          />
        </div>

        <WorkflowConnection active={approvalReached} label="recommendation" />

        {/* Row 5 — Human Approval */}
        <ApprovalPanel
          action={snapshot.recommendedAction}
          approval={snapshot.approval}
          awaitingDecision={awaitingApproval}
          isDemo={snapshot.isDemo}
          onDecide={onDecide}
        />

        {approvalReached && snapshot.stageStatus.human_approval === "SUCCEEDED" && (
          <WorkflowConnection active={reportFeeding} label="final report" />
        )}

        {/* Row 6 — Report (only once the stage is real; final resolved
            state gets the dedicated FinalReportPanel below) */}
        {snapshot.stageStatus.report !== "IDLE" && !snapshot.report && (
          <div className="mx-auto w-full max-w-xs">
            <AgentStation
              stage="report"
              status={snapshot.stageStatus.report}
              summary={findingSummary(snapshot, "report")}
              onSelect={() => setSelectedStage("report")}
              size="lg"
            />
          </div>
        )}

        {snapshot.report && <FinalReportPanel snapshot={snapshot} />}
      </main>

      {footer}

      <AgentDetailPanel stage={selectedStage} snapshot={snapshot} onClose={() => setSelectedStage(null)} />
      <EvidencePanel open={evidenceOpen} onClose={() => setEvidenceOpen(false)} evidence={snapshot.evidenceChain} />
    </div>
  );
}
