"use client";

import { motion } from "framer-motion";
import { cn } from "@/lib/utils";
import type { AgentStatus, WorkflowStageId } from "@/lib/types/workflow";
import { STAGE_LABELS } from "@/lib/types/workflow";
import { AgentCharacter } from "./AgentCharacter";
import { AgentMonitor } from "./AgentMonitor";
import { StatusBadge } from "@/components/ui/status-badge";

export function AgentStation({
  stage,
  status,
  summary,
  onSelect,
  size = "md",
}: {
  stage: WorkflowStageId;
  status: AgentStatus;
  summary?: string | null;
  onSelect: () => void;
  size?: "md" | "lg";
}) {
  const active = status === "RUNNING" || status === "WAITING";

  return (
    <motion.button
      type="button"
      onClick={onSelect}
      layout
      className={cn(
        "group relative flex w-full flex-col items-center gap-2 rounded-lg border border-border bg-surface p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent",
        "hover:border-accent/40 hover:bg-surface-raised",
        active && "border-accent/50 shadow-glow-accent",
        status === "FAILED" && "border-danger/50 shadow-glow-danger",
        status === "SUCCEEDED" && "border-success/30",
        size === "lg" && "p-4",
      )}
      aria-label={`${STAGE_LABELS[stage]} — ${status.toLowerCase()}. View details.`}
    >
      <div className="flex w-full items-start justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-widest text-foreground/90">
          {STAGE_LABELS[stage]}
        </span>
        <StatusBadge status={status} />
      </div>

      <AgentCharacter status={status} className={size === "lg" ? "scale-110" : undefined} />

      <AgentMonitor stage={stage} status={status} summary={summary} className="mt-1" />
    </motion.button>
  );
}
