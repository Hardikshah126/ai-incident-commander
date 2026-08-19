"use client";

import { motion, AnimatePresence } from "framer-motion";
import { X, GitBranch, LineChart, ScrollText, ShieldCheck } from "lucide-react";
import type { EvidenceItem } from "@/lib/types/incident";
import { cn } from "@/lib/utils";

const SOURCE_META: Record<EvidenceItem["source"], { label: string; icon: typeof GitBranch; color: string }> = {
  deployment: { label: "Deployment", icon: GitBranch, color: "text-accent" },
  metrics: { label: "Metrics", icon: LineChart, color: "text-warning" },
  logs: { label: "Logs", icon: ScrollText, color: "text-danger" },
  verification: { label: "Verification", icon: ShieldCheck, color: "text-success" },
};

export function EvidencePanel({
  open,
  onClose,
  evidence,
}: {
  open: boolean;
  onClose: () => void;
  evidence: EvidenceItem[];
}) {
  return (
    <AnimatePresence>
      {open && (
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
            aria-label="Evidence chain"
          >
            <div className="flex items-center justify-between border-b border-border px-5 py-4">
              <div>
                <h2 className="text-sm font-bold uppercase tracking-widest text-foreground">Evidence Chain</h2>
                <p className="text-xs text-muted-foreground">Traceable to persisted evidence records</p>
              </div>
              <button
                onClick={onClose}
                className="rounded-md p-1.5 text-muted-foreground hover:bg-surface-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                aria-label="Close evidence panel"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="scrollbar-thin flex-1 overflow-y-auto px-5 py-4">
              {evidence.length === 0 ? (
                <p className="text-sm text-muted-foreground">No evidence retrieved yet.</p>
              ) : (
                <ol className="space-y-0">
                  {evidence.map((item, i) => {
                    const meta = SOURCE_META[item.source];
                    const Icon = meta.icon;
                    return (
                      <motion.li
                        key={item.id}
                        initial={{ opacity: 0, y: 8 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: i * 0.05 }}
                        className="relative pb-6 pl-8 last:pb-0"
                      >
                        {i < evidence.length - 1 && (
                          <span className="absolute left-[11px] top-6 h-full w-px bg-border" aria-hidden />
                        )}
                        <span
                          className={cn(
                            "absolute left-0 top-0.5 flex h-6 w-6 items-center justify-center rounded-full border border-border bg-surface-raised",
                            meta.color,
                          )}
                        >
                          <Icon className="h-3 w-3" />
                        </span>
                        <p className={cn("text-[10px] font-semibold uppercase tracking-widest", meta.color)}>
                          {meta.label}
                          {item.timestamp && (
                            <span className="ml-2 font-mono font-normal normal-case text-muted-foreground">
                              {item.timestamp}
                            </span>
                          )}
                        </p>
                        <p className="mt-0.5 text-sm font-medium text-foreground">{item.label}</p>
                        <p className="mt-0.5 text-xs text-muted-foreground">{item.detail}</p>
                        <p className="mt-1 font-mono text-[10px] text-muted-foreground/60">id: {item.id}</p>
                      </motion.li>
                    );
                  })}
                </ol>
              )}
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>
  );
}
