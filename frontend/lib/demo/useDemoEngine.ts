"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { IncidentSnapshot } from "@/lib/types/incident";
import { createInitialSnapshot, DEMO_STEPS } from "./timeline";

export type DemoSpeed = 1 | 2;

export interface DemoEngine {
  snapshot: IncidentSnapshot;
  playing: boolean;
  speed: DemoSpeed;
  /** True once the timeline has reached the human-approval pause point
   * and no decision has been recorded yet. */
  awaitingApproval: boolean;
  finished: boolean;
  start: () => void;
  pause: () => void;
  resume: () => void;
  replay: () => void;
  setSpeed: (speed: DemoSpeed) => void;
  decide: (decision: "APPROVED" | "REJECTED", rejectionReason?: string) => void;
}

/** Drives the Demo Replay script (lib/demo/timeline.ts) forward on a
 * timer, pausing automatically at the human-approval step until the
 * caller supplies a decision via `decide`. Never fetches anything --
 * this is Phase 1's entire Demo Replay data source. */
export function useDemoEngine(): DemoEngine {
  const [stepIndex, setStepIndex] = useState(-1);
  const [snapshot, setSnapshot] = useState<IncidentSnapshot>(createInitialSnapshot);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeedState] = useState<DemoSpeed>(1);
  const [awaitingApproval, setAwaitingApproval] = useState(false);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearTimer = useCallback(() => {
    if (timeoutRef.current) {
      clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    }
  }, []);

  const finished = stepIndex >= DEMO_STEPS.length - 1;

  useEffect(() => {
    if (!playing || awaitingApproval || finished) return;
    const nextIndex = stepIndex + 1;
    const step = DEMO_STEPS[nextIndex];
    if (!step) return;

    timeoutRef.current = setTimeout(() => {
      setSnapshot((prev) => step.apply(prev));
      setStepIndex(nextIndex);
      if (step.pauseForApproval) {
        setAwaitingApproval(true);
        setPlaying(false);
      }
    }, step.delayMs / speed);

    return clearTimer;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, stepIndex, speed, awaitingApproval, finished]);

  const start = useCallback(() => {
    clearTimer();
    setStepIndex(-1);
    setSnapshot(createInitialSnapshot());
    setAwaitingApproval(false);
    setPlaying(true);
  }, [clearTimer]);

  const pause = useCallback(() => {
    clearTimer();
    setPlaying(false);
  }, [clearTimer]);

  const resume = useCallback(() => {
    if (awaitingApproval || finished) return;
    setPlaying(true);
  }, [awaitingApproval, finished]);

  const replay = useCallback(() => start(), [start]);

  const setSpeed = useCallback((s: DemoSpeed) => setSpeedState(s), []);

  const decide = useCallback(
    (decision: "APPROVED" | "REJECTED", rejectionReason?: string) => {
      if (!awaitingApproval) return;
      setSnapshot((prev) => ({
        ...prev,
        stageStatus: { ...prev.stageStatus, human_approval: "SUCCEEDED" },
        approval: {
          approvalId: "demo-approval-1",
          decision,
          decidedAt: new Date().toISOString(),
          rejectionReason: decision === "REJECTED" ? rejectionReason ?? "Rejected in demo replay." : null,
        },
      }));
      setAwaitingApproval(false);
      setPlaying(true);
    },
    [awaitingApproval],
  );

  useEffect(() => clearTimer, [clearTimer]);

  return { snapshot, playing, speed, awaitingApproval, finished, start, pause, resume, replay, setSpeed, decide };
}
