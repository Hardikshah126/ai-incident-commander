"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ShieldAlert, Check, X } from "lucide-react";
import type { RecommendedAction, ApprovalRecord } from "@/lib/types/incident";
import { Button } from "@/components/ui/button";
import { ConfidenceBar } from "@/components/ui/panel";
import { cn } from "@/lib/utils";

const RISK_COLOR: Record<string, string> = {
  SAFE: "text-success border-success/40",
  LOW: "text-success border-success/40",
  MEDIUM: "text-warning border-warning/40",
  HIGH: "text-danger border-danger/40",
};

/**
 * The Human Approval gate. When a decision is required, this pauses the
 * room and becomes the primary focus. Never claims a decision was
 * persisted unless the caller's onDecide actually succeeded against a
 * real backend (see WarRoom.tsx / lib/api for the Live-mode wiring) —
 * in Demo mode `isDemo` keeps this labeled accordingly.
 */
export function ApprovalPanel({
  action,
  approval,
  awaitingDecision,
  isDemo,
  onDecide,
}: {
  action: RecommendedAction | null;
  approval: ApprovalRecord | null;
  awaitingDecision: boolean;
  isDemo: boolean;
  onDecide: (decision: "APPROVED" | "REJECTED", rejectionReason?: string) => void | Promise<void>;
}) {
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);

  if (!action) return null;

  const decided = approval && approval.decision !== "PENDING";

  return (
    <AnimatePresence>
      {(awaitingDecision || decided) && (
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          className={cn(
            "mx-auto w-full max-w-xl rounded-lg border-2 bg-surface-raised shadow-station",
            awaitingDecision ? "border-warning shadow-[0_0_40px_-8px_hsl(var(--warning)/0.5)]" : "border-border",
          )}
          role="region"
          aria-label="Human approval decision"
        >
          <div className="flex items-center gap-2 border-b border-border px-5 py-3">
            <ShieldAlert className={cn("h-4 w-4", awaitingDecision ? "text-warning" : "text-muted-foreground")} />
            <h2 className="text-xs font-bold uppercase tracking-[0.2em] text-foreground">
              {awaitingDecision ? "Human Decision Required" : "Human Decision Recorded"}
            </h2>
            {isDemo && (
              <span className="ml-auto rounded-full border border-warning/40 px-2 py-0.5 text-[10px] uppercase tracking-widest text-warning">
                Demo Replay
              </span>
            )}
          </div>

          <div className="space-y-3 px-5 py-4">
            <div>
              <p className="text-[10px] uppercase tracking-widest text-muted-foreground">Recommended Action</p>
              <p className="mt-1 text-sm font-medium text-foreground">{action.action}</p>
              <p className="mt-1 text-xs text-muted-foreground">{action.rationale}</p>
            </div>

            <div className="grid grid-cols-2 gap-4">
              <div>
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground">Risk</p>
                <span
                  className={cn(
                    "mt-1 inline-block rounded border px-1.5 py-0.5 text-xs font-bold",
                    RISK_COLOR[action.riskLevel],
                  )}
                >
                  {action.riskLevel}
                </span>
              </div>
              <div>
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground">Confidence</p>
                <ConfidenceBar value={action.confidence} className="mt-1.5" />
              </div>
            </div>

            {decided ? (
              <div
                className={cn(
                  "flex items-center gap-2 rounded-md border px-3 py-2 text-sm font-medium",
                  approval!.decision === "APPROVED"
                    ? "border-success/40 text-success"
                    : "border-danger/40 text-danger",
                )}
              >
                {approval!.decision === "APPROVED" ? <Check className="h-4 w-4" /> : <X className="h-4 w-4" />}
                {approval!.decision}
                {approval!.rejectionReason && (
                  <span className="ml-1 font-normal text-muted-foreground">— {approval!.rejectionReason}</span>
                )}
              </div>
            ) : rejecting ? (
              <div className="space-y-2">
                <label htmlFor="rejection-reason" className="text-[10px] uppercase tracking-widest text-muted-foreground">
                  Rejection reason (optional)
                </label>
                <textarea
                  id="rejection-reason"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  rows={2}
                  className="w-full rounded-md border border-border bg-background px-2.5 py-2 text-sm text-foreground placeholder:text-muted-foreground/60 focus:outline-none focus:ring-2 focus:ring-accent"
                  placeholder="Why is this action being rejected?"
                />
                <div className="flex justify-end gap-2">
                  <Button variant="ghost" size="sm" onClick={() => setRejecting(false)} disabled={submitting}>
                    Cancel
                  </Button>
                  <Button
                    variant="danger"
                    size="sm"
                    disabled={submitting}
                    onClick={async () => {
                      setSubmitting(true);
                      await onDecide("REJECTED", reason || undefined);
                      setSubmitting(false);
                    }}
                  >
                    Confirm Reject
                  </Button>
                </div>
              </div>
            ) : (
              <div className="flex gap-3 pt-1">
                <Button
                  variant="success"
                  size="lg"
                  className="flex-1"
                  disabled={submitting}
                  onClick={async () => {
                    setSubmitting(true);
                    await onDecide("APPROVED");
                    setSubmitting(false);
                  }}
                >
                  <Check className="h-4 w-4" /> Approve
                </Button>
                <Button
                  variant="danger"
                  size="lg"
                  className="flex-1"
                  disabled={submitting}
                  onClick={() => setRejecting(true)}
                >
                  <X className="h-4 w-4" /> Reject
                </Button>
              </div>
            )}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
