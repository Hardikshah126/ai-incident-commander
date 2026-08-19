"use client";

import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { Activity, Radio } from "lucide-react";
import { cn } from "@/lib/utils";
import type { IncidentSnapshot } from "@/lib/types/incident";
import { STAGE_LABELS } from "@/lib/types/workflow";

const SEVERITY_COLOR: Record<string, string> = {
  LOW: "text-muted-foreground border-border",
  MEDIUM: "text-warning border-warning/40",
  HIGH: "text-danger border-danger/40",
  CRITICAL: "text-danger border-danger bg-danger/10",
};

const WORKFLOW_LABEL: Record<IncidentSnapshot["workflowStatus"], string> = {
  IDLE: "Standing By",
  RUNNING: "Investigation Active",
  PENDING_APPROVAL: "Awaiting Human Decision",
  COMPLETED: "Resolved",
  FAILED: "Investigation Failed",
};

function useElapsed(raisedAt: string, running: boolean) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    if (!running) return;
    const start = new Date(raisedAt).getTime();
    const tick = () => setElapsed(Math.max(0, Math.floor((Date.now() - start) / 1000)));
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [raisedAt, running]);
  return elapsed;
}

function formatElapsed(seconds: number) {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export function WarRoomHeader({ snapshot, isDemo }: { snapshot: IncidentSnapshot; isDemo: boolean }) {
  const running = snapshot.workflowStatus === "RUNNING" || snapshot.workflowStatus === "PENDING_APPROVAL";
  const elapsed = useElapsed(snapshot.raisedAt, running);

  return (
    <header className="border-b border-border bg-surface/80 backdrop-blur">
      <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-3 px-5 py-4">
        <div className="flex items-center gap-3">
          <Activity className="h-5 w-5 text-accent" aria-hidden />
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-sm font-bold uppercase tracking-[0.2em] text-foreground">
                AI Incident Commander
              </h1>
              <span
                className={cn(
                  "rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-widest",
                  isDemo ? "border-warning/40 text-warning" : "border-success/40 text-success",
                )}
              >
                {isDemo ? "Demo Replay" : "Live"}
              </span>
            </div>
            <p className="mt-0.5 font-mono text-xs text-muted-foreground">
              {snapshot.incidentId} · {snapshot.service}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
          <HeaderStat
            label="Severity"
            value={
              <span className={cn("rounded border px-1.5 py-0.5 text-xs font-bold", SEVERITY_COLOR[snapshot.severity])}>
                {snapshot.severity}
              </span>
            }
          />
          <HeaderStat label="Status" value={WORKFLOW_LABEL[snapshot.workflowStatus]} />
          <HeaderStat
            label="Current Stage"
            value={snapshot.activeStage ? STAGE_LABELS[snapshot.activeStage] : "—"}
          />
          <HeaderStat
            label="Confidence"
            value={snapshot.overallConfidence != null ? `${Math.round(snapshot.overallConfidence * 100)}%` : "—"}
          />
          <HeaderStat label="Elapsed" value={formatElapsed(elapsed)} mono />
          <div className="flex items-center gap-1.5 text-xs text-success">
            <motion.span
              className="h-1.5 w-1.5 rounded-full bg-success"
              animate={{ opacity: [1, 0.4, 1] }}
              transition={{ duration: 2, repeat: Infinity }}
            />
            <Radio className="h-3.5 w-3.5" aria-hidden />
            <span className="uppercase tracking-widest">System Online</span>
          </div>
        </div>
      </div>
    </header>
  );
}

function HeaderStat({ label, value, mono }: { label: string; value: React.ReactNode; mono?: boolean }) {
  return (
    <div className="flex flex-col">
      <span className="text-[10px] uppercase tracking-widest text-muted-foreground">{label}</span>
      <span className={cn("text-sm font-medium text-foreground", mono && "font-mono")}>{value}</span>
    </div>
  );
}
