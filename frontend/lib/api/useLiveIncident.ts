"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { IncidentSnapshot } from "@/lib/types/incident";
import { ApiError, getIncidentSnapshot, submitApproval } from "./client";

const POLL_MS = 4000;

/**
 * Polls the real backend for one incident's current persisted state.
 * The backend runs the whole graph synchronously in a single call today
 * (no background job queue -- see docs/DEVELOPMENT.md), so most
 * incidents are already COMPLETE the moment they're queryable; polling
 * still matters for (a) an incident whose approval is still PENDING and
 * (b) an investigation started elsewhere finishing while this page is
 * open. Stops polling once the incident is fully resolved (a report
 * exists and approval is no longer PENDING) or failed.
 */
export function useLiveIncident(incidentId: string) {
  const [snapshot, setSnapshot] = useState<IncidentSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const fetchOnce = useCallback(async () => {
    try {
      const s = await getIncidentSnapshot(incidentId);
      setSnapshot(s);
      setError(null);
      return s;
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not reach the backend.");
      return null;
    } finally {
      setLoading(false);
    }
  }, [incidentId]);

  useEffect(() => {
    let cancelled = false;

    async function tick() {
      const s = await fetchOnce();
      if (cancelled) return;
      const resolved = s && s.report && s.approval?.decision !== "PENDING";
      const failed = s && s.workflowStatus === "FAILED";
      if (resolved || failed) {
        if (intervalRef.current) clearInterval(intervalRef.current);
      }
    }

    tick();
    intervalRef.current = setInterval(tick, POLL_MS);
    return () => {
      cancelled = true;
      if (intervalRef.current) clearInterval(intervalRef.current);
    };
  }, [fetchOnce]);

  const decide = useCallback(
    async (decision: "APPROVED" | "REJECTED", rejectionReason?: string) => {
      setSubmitting(true);
      try {
        await submitApproval(incidentId, decision, rejectionReason);
        await fetchOnce();
      } catch (e) {
        setError(e instanceof ApiError ? e.message : "Could not submit the decision.");
      } finally {
        setSubmitting(false);
      }
    },
    [incidentId, fetchOnce],
  );

  return { snapshot, error, loading, submitting, decide, refetch: fetchOnce };
}
