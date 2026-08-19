import Link from "next/link";
import { cn } from "@/lib/utils";

export function ModeToggle({ active }: { active: "demo" | "live" }) {
  return (
    <div className="flex items-center justify-center gap-1 border-b border-border bg-background py-2" role="tablist" aria-label="Data source">
      <Link
        href="/"
        role="tab"
        aria-selected={active === "demo"}
        className={cn(
          "rounded-md px-3 py-1.5 text-xs font-semibold uppercase tracking-widest transition-colors",
          active === "demo" ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:text-foreground",
        )}
      >
        Demo Replay
      </Link>
      <Link
        href="/incidents"
        role="tab"
        aria-selected={active === "live"}
        className={cn(
          "rounded-md px-3 py-1.5 text-xs font-semibold uppercase tracking-widest transition-colors",
          active === "live" ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:text-foreground",
        )}
      >
        Live Incidents
      </Link>
    </div>
  );
}
