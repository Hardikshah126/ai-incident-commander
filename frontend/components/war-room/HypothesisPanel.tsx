"use client";

import { motion } from "framer-motion";
import { Brain } from "lucide-react";
import type { RCAHypothesis } from "@/lib/types/incident";
import { Panel, PanelHeader, PanelTitle, ConfidenceBar } from "@/components/ui/panel";
import { cn } from "@/lib/utils";

export function HypothesisPanel({ hypotheses }: { hypotheses: RCAHypothesis[] }) {
  if (hypotheses.length === 0) return null;
  const sorted = [...hypotheses].sort((a, b) => b.confidence - a.confidence);

  return (
    <Panel>
      <PanelHeader>
        <div className="flex items-center gap-2">
          <Brain className="h-3.5 w-3.5 text-accent" />
          <PanelTitle>Competing Hypotheses</PanelTitle>
        </div>
        <span className="text-[10px] text-muted-foreground">{hypotheses.length} considered</span>
      </PanelHeader>
      <ul className="divide-y divide-border">
        {sorted.map((h) => (
          <motion.li
            key={h.hypothesisId}
            initial={{ opacity: 0, x: -8 }}
            animate={{ opacity: 1, x: 0 }}
            className={cn("px-4 py-3", h.preferred && "bg-success/5")}
          >
            <div className="flex items-start justify-between gap-3">
              <p className={cn("text-sm", h.preferred ? "font-semibold text-foreground" : "text-foreground/85")}>
                {h.description}
              </p>
              {h.preferred && (
                <span className="shrink-0 rounded-full border border-success/40 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-widest text-success">
                  Selected
                </span>
              )}
            </div>
            <ConfidenceBar value={h.confidence} className="mt-2" />
            <div className="mt-1.5 flex gap-4 text-[10px] text-muted-foreground">
              <span>{h.supportingEvidenceIds.length} supporting</span>
              {h.contradictingEvidenceIds.length > 0 && (
                <span>{h.contradictingEvidenceIds.length} contradicting</span>
              )}
            </div>
          </motion.li>
        ))}
      </ul>
    </Panel>
  );
}
