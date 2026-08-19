"use client";

import { WarRoom } from "@/components/war-room/WarRoom";
import { DemoControls } from "@/components/war-room/DemoControls";
import { ModeToggle } from "@/components/war-room/ModeToggle";
import { useDemoEngine } from "@/lib/demo/useDemoEngine";

/**
 * Demo Replay — the default landing experience. Fully self-contained:
 * no backend, no API key, deterministic script grounded in the real
 * N+1 scenario (backend/app/spe/n_plus_one.py) and this project's
 * actually-observed agent behavior. See lib/demo/.
 */
export default function DemoPage() {
  const engine = useDemoEngine();

  return (
    <div className="flex min-h-screen flex-col">
      <ModeToggle active="demo" />
      <div className="flex-1">
        <WarRoom
          snapshot={engine.snapshot}
          awaitingApproval={engine.awaitingApproval}
          onDecide={engine.decide}
          footer={<DemoControls engine={engine} />}
        />
      </div>
    </div>
  );
}
