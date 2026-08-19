"use client";

import { motion, useReducedMotion } from "framer-motion";
import { CheckCircle2, AlertTriangle } from "lucide-react";
import type { AgentStatus } from "@/lib/types/workflow";
import { cn } from "@/lib/utils";

const STATUS_COLOR: Record<AgentStatus, string> = {
  IDLE: "hsl(var(--muted-foreground))",
  WAITING: "hsl(var(--warning))",
  RUNNING: "hsl(var(--accent))",
  SUCCEEDED: "hsl(var(--success))",
  FAILED: "hsl(var(--danger))",
};

/**
 * A stylized, consistent illustrated operator silhouette (not
 * photorealistic, not emoji). Visual state is entirely driven by
 * `status`, which reflects the real investigation workflow — see
 * AgentStation.tsx for how status is derived.
 */
export function AgentCharacter({ status, className }: { status: AgentStatus; className?: string }) {
  const reduceMotion = useReducedMotion();
  const color = STATUS_COLOR[status];

  const bodyAnimate =
    status === "RUNNING" && !reduceMotion
      ? { y: [0, -2, 0] }
      : status === "IDLE" && !reduceMotion
        ? { y: [0, -1, 0] }
        : { y: 0 };
  const bodyTransition =
    status === "RUNNING"
      ? { duration: 0.9, repeat: Infinity, ease: "easeInOut" as const }
      : { duration: 3.2, repeat: Infinity, ease: "easeInOut" as const };

  return (
    <div className={cn("relative flex items-center justify-center", className)} aria-hidden>
      <motion.svg
        width="72"
        height="72"
        viewBox="0 0 72 72"
        animate={bodyAnimate}
        transition={bodyTransition}
        style={{ opacity: status === "IDLE" ? 0.6 : status === "WAITING" ? 0.75 : 1 }}
      >
        {/* ambient status ring */}
        <motion.circle
          cx="36"
          cy="30"
          r="26"
          fill="none"
          stroke={color}
          strokeOpacity={0.25}
          strokeWidth="1.5"
          animate={status === "RUNNING" && !reduceMotion ? { r: [24, 27, 24] } : {}}
          transition={{ duration: 1.6, repeat: Infinity, ease: "easeInOut" }}
        />

        {/* shoulders / torso */}
        <path
          d="M14 66 C14 48 22 40 36 40 C50 40 58 48 58 66 Z"
          fill="hsl(var(--surface-raised))"
          stroke={color}
          strokeWidth="1.5"
        />

        {/* head */}
        <circle cx="36" cy="24" r="14" fill="hsl(var(--surface-raised))" stroke={color} strokeWidth="1.5" />

        {/* visor / HUD line — the "activity" indicator */}
        <motion.rect
          x="26"
          y="21"
          width="20"
          height="4"
          rx="2"
          fill={color}
          animate={
            status === "RUNNING" && !reduceMotion
              ? { opacity: [0.5, 1, 0.5] }
              : { opacity: status === "IDLE" ? 0.35 : 0.9 }
          }
          transition={{ duration: 1.1, repeat: status === "RUNNING" ? Infinity : 0, ease: "easeInOut" }}
        />
      </motion.svg>

      {status === "SUCCEEDED" && (
        <motion.div
          initial={{ scale: 0, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          transition={{ type: "spring", stiffness: 400, damping: 20 }}
          className="absolute -bottom-1 -right-1 rounded-full bg-background"
        >
          <CheckCircle2 className="h-5 w-5 text-success" strokeWidth={2.5} />
        </motion.div>
      )}
      {status === "FAILED" && (
        <motion.div
          initial={{ scale: 0, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          transition={{ type: "spring", stiffness: 400, damping: 20 }}
          className="absolute -bottom-1 -right-1 rounded-full bg-background"
        >
          <AlertTriangle className="h-5 w-5 text-danger" strokeWidth={2.5} />
        </motion.div>
      )}
    </div>
  );
}
