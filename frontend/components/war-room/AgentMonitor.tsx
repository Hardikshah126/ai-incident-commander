"use client";

import { motion, useReducedMotion, AnimatePresence } from "framer-motion";
import { cn } from "@/lib/utils";
import type { AgentStatus, WorkflowStageId } from "@/lib/types/workflow";

const LOG_LINES = [
  "GET /candidates/search 200 894ms",
  "WARN pool utilization high (18/20)",
  "ERROR ConnectionPoolExhaustedError",
  "ERROR QueryTimeoutError (5241ms)",
  "WARN pool utilization high (19/20)",
];

function LogsActivity() {
  return (
    <div className="flex h-full flex-col justify-end gap-0.5 overflow-hidden font-mono text-[10px] leading-tight text-muted-foreground">
      {LOG_LINES.map((line, i) => (
        <motion.div
          key={line}
          initial={{ opacity: 0, x: -6 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ delay: i * 0.35 }}
          className={cn(line.startsWith("ERROR") && "text-danger", line.startsWith("WARN") && "text-warning")}
        >
          {line}
        </motion.div>
      ))}
    </div>
  );
}

function MetricsActivity() {
  const bars = [0.35, 0.9, 0.55, 0.75, 0.4];
  return (
    <div className="flex h-full items-end gap-1.5 px-1">
      {bars.map((b, i) => (
        <motion.div
          key={i}
          className="flex-1 rounded-t bg-accent/70"
          initial={{ height: "10%" }}
          animate={{ height: [`${b * 40}%`, `${b * 100}%`, `${b * 60}%`] }}
          transition={{ duration: 1.4, repeat: Infinity, repeatType: "reverse", delay: i * 0.12 }}
        />
      ))}
    </div>
  );
}

function DeploymentActivity() {
  return (
    <div className="flex h-full flex-col justify-center gap-1 font-mono text-[10px] text-muted-foreground">
      <div>$ git log --oneline -1</div>
      <div className="text-accent">3eb13b9 release: v1.5.0</div>
      <div>scanning changed files…</div>
    </div>
  );
}

function AnalysisActivity() {
  return (
    <div className="flex h-full flex-col justify-center gap-1.5 px-1">
      {[0, 1, 2].map((i) => (
        <motion.div
          key={i}
          className="h-1.5 rounded-full bg-accent/60"
          style={{ width: `${70 - i * 18}%` }}
          animate={{ opacity: [0.3, 1, 0.3] }}
          transition={{ duration: 1.2, repeat: Infinity, delay: i * 0.2 }}
        />
      ))}
    </div>
  );
}

function activityFor(stage: WorkflowStageId) {
  switch (stage) {
    case "logs":
      return <LogsActivity />;
    case "metrics":
      return <MetricsActivity />;
    case "deployment":
      return <DeploymentActivity />;
    default:
      return <AnalysisActivity />;
  }
}

export function AgentMonitor({
  stage,
  status,
  summary,
  className,
}: {
  stage: WorkflowStageId;
  status: AgentStatus;
  summary?: string | null;
  className?: string;
}) {
  const reduceMotion = useReducedMotion();

  return (
    <div
      className={cn(
        "relative h-16 w-full overflow-hidden rounded-md border border-border bg-background/80 p-2",
        status === "RUNNING" && "border-accent/50",
        status === "FAILED" && "border-danger/50",
        className,
      )}
    >
      {status === "RUNNING" && !reduceMotion && (
        <motion.div
          className="pointer-events-none absolute inset-x-0 h-8 bg-gradient-to-b from-transparent via-accent/10 to-transparent"
          animate={{ y: ["-100%", "300%"] }}
          transition={{ duration: 2.2, repeat: Infinity, ease: "linear" }}
        />
      )}

      <AnimatePresence mode="wait">
        {status === "IDLE" && (
          <motion.div
            key="idle"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="flex h-full items-center justify-center font-mono text-[10px] uppercase tracking-widest text-muted-foreground/50"
          >
            standby
          </motion.div>
        )}
        {status === "WAITING" && (
          <motion.div
            key="waiting"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="flex h-full items-center justify-center font-mono text-[10px] uppercase tracking-widest text-warning"
          >
            awaiting decision
          </motion.div>
        )}
        {status === "RUNNING" && (
          <motion.div key="running" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="h-full">
            {activityFor(stage)}
          </motion.div>
        )}
        {(status === "SUCCEEDED" || status === "FAILED") && (
          <motion.div
            key="done"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className={cn(
              "line-clamp-3 h-full overflow-hidden text-[10.5px] leading-snug",
              status === "FAILED" ? "text-danger" : "text-muted-foreground",
            )}
          >
            {summary ?? (status === "FAILED" ? "Stage failed." : "Complete.")}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
