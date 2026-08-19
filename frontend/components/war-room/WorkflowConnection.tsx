"use client";

import { motion, useReducedMotion } from "framer-motion";
import { cn } from "@/lib/utils";

/** A vertical connector between two rows of the War Room, with a small
 * animated packet traveling along it while evidence/control is actively
 * flowing downstream. Deliberately understated — see design principles
 * (no visual noise). */
export function WorkflowConnection({
  active,
  label,
  className,
}: {
  /** True while the upstream stage has produced output that's flowing
   * into the downstream stage (e.g. evidence aggregation into RCA). */
  active: boolean;
  label?: string;
  className?: string;
}) {
  const reduceMotion = useReducedMotion();

  return (
    <div className={cn("relative flex flex-col items-center py-1", className)} aria-hidden>
      <div className="relative h-8 w-px bg-border">
        {active && (
          <div className={cn("absolute inset-0 w-px", "bg-gradient-to-b from-transparent via-accent to-transparent")} />
        )}
        {active && !reduceMotion && (
          <motion.span
            className="absolute left-1/2 top-0 h-1.5 w-1.5 -translate-x-1/2 rounded-full bg-accent shadow-glow-accent"
            animate={{ top: ["0%", "100%"] }}
            transition={{ duration: 0.9, repeat: Infinity, ease: "linear" }}
          />
        )}
      </div>
      <svg width="10" height="6" viewBox="0 0 10 6" className={cn("text-border", active && "text-accent")}>
        <path d="M0 0 L5 6 L10 0" fill="none" stroke="currentColor" strokeWidth="1.5" />
      </svg>
      {label && (
        <span className="mt-0.5 text-[9px] uppercase tracking-widest text-muted-foreground">{label}</span>
      )}
    </div>
  );
}
