"use client";

import { motion } from "framer-motion";
import { FileCheck2 } from "lucide-react";
import type { IncidentSnapshot } from "@/lib/types/incident";
import { Panel, PanelHeader, PanelTitle } from "@/components/ui/panel";
import { cn } from "@/lib/utils";

export function FinalReportPanel({ snapshot }: { snapshot: IncidentSnapshot }) {
  if (!snapshot.report) return null;

  const preferredHypothesis = snapshot.hypotheses.find((h) => h.preferred) ?? snapshot.hypotheses[0];

  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.98 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.4 }}
      className="mx-auto w-full max-w-2xl"
    >
      <Panel className="border-success/30">
        <PanelHeader className="border-success/20">
          <div className="flex items-center gap-2">
            <FileCheck2 className="h-4 w-4 text-success" />
            <PanelTitle className="text-success">Incident Resolved</PanelTitle>
          </div>
          {snapshot.isDemo && (
            <span className="rounded-full border border-warning/40 px-2 py-0.5 text-[10px] uppercase tracking-widest text-warning">
              Demo Replay
            </span>
          )}
        </PanelHeader>

        <div className="grid grid-cols-2 gap-x-6 gap-y-4 px-5 py-4 sm:grid-cols-3">
          <Stat label="Root Cause" span={3}>
            {preferredHypothesis?.description ?? "—"}
          </Stat>
          <Stat label="Evidence">{snapshot.evidenceChain.length} observations</Stat>
          <Stat label="Hypotheses">{snapshot.hypotheses.length}</Stat>
          <Stat label="Verification">{snapshot.verification?.status ?? "—"}</Stat>
          <Stat label="Confidence">
            {snapshot.verification ? `${Math.round(snapshot.verification.confidence * 100)}%` : "—"}
          </Stat>
          <Stat label="Human Approval" span={2}>
            <span
              className={cn(
                "font-semibold",
                snapshot.approval?.decision === "APPROVED" ? "text-success" : "text-danger",
              )}
            >
              {snapshot.approval?.decision ?? "—"}
            </span>
          </Stat>
          <Stat label="Remediation" span={3}>
            {snapshot.recommendedAction?.action ?? "—"}
          </Stat>
        </div>

        <div className="border-t border-border px-5 py-4">
          <p className="text-[10px] uppercase tracking-widest text-muted-foreground">Final Report</p>
          <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-foreground/90">
            {snapshot.report.narrative}
          </p>
        </div>
      </Panel>
    </motion.div>
  );
}

function Stat({ label, children, span }: { label: string; children: React.ReactNode; span?: number }) {
  return (
    <div className={span === 3 ? "col-span-2 sm:col-span-3" : span === 2 ? "col-span-2" : undefined}>
      <p className="text-[10px] uppercase tracking-widest text-muted-foreground">{label}</p>
      <p className="mt-0.5 text-sm text-foreground">{children}</p>
    </div>
  );
}
