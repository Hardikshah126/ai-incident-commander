"use client";

import { useParams } from "next/navigation";
import { Loader2, AlertCircle } from "lucide-react";
import { WarRoom } from "@/components/war-room/WarRoom";
import { ModeToggle } from "@/components/war-room/ModeToggle";
import { useLiveIncident } from "@/lib/api/useLiveIncident";

/**
 * Live incident detail — the real War Room, fed entirely by
 * lib/api/client.ts (backend/app/api/incidents.py). Approval decisions
 * submitted here are real HTTP calls that persist a real `Approval`
 * row; nothing is claimed to be saved unless the backend actually
 * accepted it (a failed request surfaces as a visible error, never a
 * silent fake success).
 */
export default function LiveIncidentPage() {
  const params = useParams<{ id: string }>();
  const { snapshot, error, loading, submitting, decide } = useLiveIncident(params.id);

  return (
    <div className="flex min-h-screen flex-col">
      <ModeToggle active="live" />

      {loading && (
        <div className="flex flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> Loading incident…
        </div>
      )}

      {!loading && error && !snapshot && (
        <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center">
          <AlertCircle className="h-6 w-6 text-danger" aria-hidden />
          <p className="text-sm text-danger">{error}</p>
        </div>
      )}

      {snapshot && (
        <WarRoom
          snapshot={snapshot}
          awaitingApproval={snapshot.workflowStatus === "PENDING_APPROVAL"}
          onDecide={decide}
          footer={
            submitting ? (
              <div className="flex items-center justify-center gap-2 border-t border-border bg-surface px-5 py-3 text-xs text-muted-foreground">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Submitting decision to the backend…
              </div>
            ) : error ? (
              <div className="flex items-center justify-center gap-2 border-t border-border bg-danger/5 px-5 py-3 text-xs text-danger">
                <AlertCircle className="h-3.5 w-3.5" /> {error}
              </div>
            ) : undefined
          }
        />
      )}
    </div>
  );
}
