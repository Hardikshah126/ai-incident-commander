import { cn } from "@/lib/utils";
import type { AgentStatus } from "@/lib/types/workflow";

const STATUS_META: Record<AgentStatus, { label: string; dot: string; text: string }> = {
  IDLE: { label: "Idle", dot: "bg-muted-foreground/50", text: "text-muted-foreground" },
  WAITING: { label: "Waiting", dot: "bg-warning", text: "text-warning" },
  RUNNING: { label: "Running", dot: "bg-accent", text: "text-accent" },
  SUCCEEDED: { label: "Succeeded", dot: "bg-success", text: "text-success" },
  FAILED: { label: "Failed", dot: "bg-danger", text: "text-danger" },
};

/** A small status pill. Status is always communicated via both color
 * AND text (never color alone) — see the accessibility requirements. */
export function StatusBadge({ status, className }: { status: AgentStatus; className?: string }) {
  const meta = STATUS_META[status];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border border-border bg-surface px-2 py-0.5 text-[11px] font-medium uppercase tracking-wider",
        meta.text,
        className,
      )}
    >
      <span
        className={cn("h-1.5 w-1.5 rounded-full", meta.dot, status === "RUNNING" && "animate-pulse-slow")}
        aria-hidden
      />
      {meta.label}
    </span>
  );
}
