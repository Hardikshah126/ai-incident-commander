"use client";

import { motion, AnimatePresence } from "framer-motion";
import { X } from "lucide-react";
import type { IncidentSnapshot } from "@/lib/types/incident";
import type { WorkflowStageId } from "@/lib/types/workflow";
import { STAGE_LABELS, STAGE_ROLES } from "@/lib/types/workflow";
import { StatusBadge } from "@/components/ui/status-badge";
import { ConfidenceBar } from "@/components/ui/panel";

/** Real tool-boundary shape for each stage (matches the actual backend
 * implementation — backend/app/agents/*.py — not invented). Investigation
 * agents make one SPE query + one LLM call; RCA/Triage/Action Planning/
 * Report make one LLM call only; Verification makes several SPE
 * queries + one LLM call; Human Approval makes zero LLM calls. */
const TOOL_SHAPE: Record<WorkflowStageId, string> = {
  triage: "1 LLM generation",
  logs: "1 SPE query, 1 LLM generation",
  metrics: "1 SPE query (×5 series), 1 LLM generation",
  deployment: "1 SPE query, 1 LLM generation",
  rca: "1 LLM generation",
  verification: "Up to 5 SPE re-queries, 1 LLM generation",
  action_planning: "1 LLM generation (confirmed path only)",
  human_approval: "None — deterministic, zero LLM calls",
  report: "1 LLM generation (narrative only)",
};

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="text-[10px] uppercase tracking-widest text-muted-foreground">{label}</p>
      <div className="mt-1 text-sm text-foreground">{children}</div>
    </div>
  );
}

export function AgentDetailPanel({
  stage,
  snapshot,
  onClose,
}: {
  stage: WorkflowStageId | null;
  snapshot: IncidentSnapshot;
  onClose: () => void;
}) {
  const open = stage !== null;
  const status = stage ? snapshot.stageStatus[stage] : "IDLE";

  return (
    <AnimatePresence>
      {open && stage && (
        <>
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-40 bg-black/60"
            onClick={onClose}
            aria-hidden
          />
          <motion.aside
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={{ type: "spring", stiffness: 320, damping: 34 }}
            className="fixed inset-y-0 right-0 z-50 flex w-full max-w-md flex-col border-l border-border bg-surface"
            role="dialog"
            aria-label={`${STAGE_LABELS[stage]} details`}
          >
            <div className="flex items-center justify-between border-b border-border px-5 py-4">
              <div>
                <h2 className="text-sm font-bold uppercase tracking-widest text-foreground">
                  {STAGE_LABELS[stage]}
                </h2>
                <div className="mt-1.5">
                  <StatusBadge status={status} />
                </div>
              </div>
              <button
                onClick={onClose}
                className="rounded-md p-1.5 text-muted-foreground hover:bg-surface-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                aria-label="Close agent details"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="scrollbar-thin flex-1 space-y-5 overflow-y-auto px-5 py-4">
              <Field label="Role">{STAGE_ROLES[stage]}</Field>
              <Field label="Tool Calls">{TOOL_SHAPE[stage]}</Field>

              {stage === "triage" && snapshot.triage && (
                <>
                  <Field label="Findings">{snapshot.triage.summary}</Field>
                  <Field label="Suspected Impact">{snapshot.triage.suspectedImpact}</Field>
                  <Field label="Confidence">
                    <ConfidenceBar value={snapshot.triage.confidence} />
                  </Field>
                </>
              )}

              {(stage === "logs" || stage === "metrics" || stage === "deployment") && (
                <StageFinding source={stage} snapshot={snapshot} />
              )}

              {stage === "rca" && snapshot.hypotheses.length > 0 && (
                <Field label="Hypotheses Considered">{snapshot.hypotheses.length}</Field>
              )}

              {stage === "verification" && snapshot.verification && (
                <>
                  <Field label="Verdict">{snapshot.verification.status}</Field>
                  <Field label="Findings">{snapshot.verification.summary}</Field>
                  <Field label="Confidence">
                    <ConfidenceBar value={snapshot.verification.confidence} />
                  </Field>
                  <Field label="Evidence">
                    {snapshot.verification.supportingEvidenceIds.length} supporting,{" "}
                    {snapshot.verification.contradictingEvidenceIds.length} contradicting
                  </Field>
                </>
              )}

              {stage === "action_planning" && snapshot.recommendedAction && (
                <>
                  <Field label="Recommended Action">{snapshot.recommendedAction.action}</Field>
                  <Field label="Rationale">{snapshot.recommendedAction.rationale}</Field>
                  <Field label="Risk">{snapshot.recommendedAction.riskLevel}</Field>
                </>
              )}

              {stage === "human_approval" && snapshot.approval && (
                <>
                  <Field label="Decision">{snapshot.approval.decision}</Field>
                  {snapshot.approval.rejectionReason && (
                    <Field label="Rejection Reason">{snapshot.approval.rejectionReason}</Field>
                  )}
                </>
              )}

              {stage === "report" && snapshot.report && (
                <Field label="Narrative">
                  <p className="whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground">
                    {snapshot.report.narrative}
                  </p>
                </Field>
              )}

              {status === "IDLE" && (
                <p className="text-xs text-muted-foreground">This stage has not run yet.</p>
              )}
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>
  );
}

function StageFinding({
  source,
  snapshot,
}: {
  source: "logs" | "metrics" | "deployment";
  snapshot: IncidentSnapshot;
}) {
  const finding = snapshot.findings[source];
  if (!finding) return <p className="text-xs text-muted-foreground">This stage has not run yet.</p>;
  return (
    <>
      <Field label="Findings">{finding.summary}</Field>
      <Field label="Reasoning">{finding.reasoningSummary}</Field>
      <Field label="Confidence">
        <ConfidenceBar value={finding.confidence} />
      </Field>
      <Field label="Evidence">{finding.evidenceRefs.length} record(s) cited</Field>
    </>
  );
}
