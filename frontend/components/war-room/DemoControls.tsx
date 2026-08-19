"use client";

import { Play, Pause, RotateCcw, Gauge } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { DemoEngine, DemoSpeed } from "@/lib/demo/useDemoEngine";

export function DemoControls({ engine }: { engine: DemoEngine }) {
  const notStarted = !engine.playing && !engine.finished && engine.snapshot.workflowStatus === "IDLE";

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border bg-surface px-5 py-3">
      <div className="flex items-center gap-2">
        {notStarted ? (
          <Button variant="primary" size="md" onClick={engine.start}>
            <Play className="h-4 w-4" /> Start Investigation
          </Button>
        ) : (
          <>
            {engine.playing ? (
              <Button variant="outline" size="md" onClick={engine.pause} disabled={engine.awaitingApproval}>
                <Pause className="h-4 w-4" /> Pause
              </Button>
            ) : (
              <Button
                variant="outline"
                size="md"
                onClick={engine.resume}
                disabled={engine.awaitingApproval || engine.finished}
              >
                <Play className="h-4 w-4" /> {engine.finished ? "Complete" : "Resume"}
              </Button>
            )}
            <Button variant="ghost" size="md" onClick={engine.replay}>
              <RotateCcw className="h-4 w-4" /> Replay
            </Button>
          </>
        )}
      </div>

      <div className="flex items-center gap-2 text-muted-foreground">
        <Gauge className="h-3.5 w-3.5" aria-hidden />
        <span className="text-xs uppercase tracking-widest">Speed</span>
        <div className="flex overflow-hidden rounded-md border border-border" role="group" aria-label="Playback speed">
          {([1, 2] as DemoSpeed[]).map((s) => (
            <button
              key={s}
              onClick={() => engine.setSpeed(s)}
              className={cn(
                "px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent",
                engine.speed === s ? "bg-accent text-accent-foreground" : "bg-transparent text-muted-foreground hover:bg-surface-raised",
              )}
              aria-pressed={engine.speed === s}
            >
              {s}×
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
