"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { RadioTower, AlertCircle, Loader2 } from "lucide-react";
import { ModeToggle } from "@/components/war-room/ModeToggle";
import { ApiError, listIncidents, type IncidentListItem } from "@/lib/api/client";

/**
 * Live Incidents — real, persisted incidents from the backend
 * (backend/app/api/incidents.py). No fabricated data: an empty or
 * unreachable backend shows an honest empty/error state, never demo
 * content relabeled as live.
 */
export default function LiveIncidentsPage() {
  const [incidents, setIncidents] = useState<IncidentListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listIncidents()
      .then(setIncidents)
      .catch((e) => setError(e instanceof ApiError ? e.message : "Could not reach the backend."));
  }, []);

  return (
    <div className="flex min-h-screen flex-col">
      <ModeToggle active="live" />
      <div className="mx-auto w-full max-w-3xl flex-1 px-6 py-10">
        <h1 className="text-sm font-bold uppercase tracking-widest text-foreground">Live Incidents</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Real, persisted incidents read from the backend. Creating a new investigation from this UI is
          not implemented yet — see README &ldquo;Frontend&rdquo; for how to start one via Python.
        </p>

        <div className="mt-6">
          {error && (
            <div className="flex items-center gap-2 rounded-md border border-danger/40 bg-danger/5 px-4 py-3 text-sm text-danger">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>
                {error} Is the backend running? (<code className="font-mono text-xs">uvicorn app.main:app</code>)
              </span>
            </div>
          )}

          {!error && incidents === null && (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> Loading…
            </div>
          )}

          {!error && incidents !== null && incidents.length === 0 && (
            <div className="flex flex-col items-center gap-3 rounded-md border border-border bg-surface py-12 text-center">
              <RadioTower className="h-6 w-6 text-muted-foreground" aria-hidden />
              <p className="text-sm text-muted-foreground">No incidents exist in the database yet.</p>
            </div>
          )}

          {!error && incidents !== null && incidents.length > 0 && (
            <ul className="divide-y divide-border rounded-md border border-border bg-surface">
              {incidents.map((i) => (
                <li key={i.incidentId}>
                  <Link
                    href={`/incidents/${i.incidentId}`}
                    className="flex items-center justify-between gap-4 px-4 py-3 transition-colors hover:bg-surface-raised focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                  >
                    <div>
                      <p className="text-sm font-medium text-foreground">{i.title}</p>
                      <p className="font-mono text-xs text-muted-foreground">
                        {i.incidentId.slice(0, 8)} {i.service ? `· ${i.service}` : ""}
                      </p>
                    </div>
                    <span className="text-xs uppercase tracking-widest text-muted-foreground">{i.status}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
