/**
 * Static facts for the Demo Replay scenario. Every value here is taken
 * directly from the real, deterministic N+1 scenario implementation
 * (backend/app/spe/n_plus_one.py) — service name, deployment change
 * summary/changed files, metric baseline->peak targets, timeline
 * offsets, and log error types are copied from that file, not invented.
 * Sample metric readings are representative points within that file's
 * actual ramp ranges (±10% jitter is applied there too).
 *
 * This is clearly-labeled demo data (see lib/demo/engine.ts) — it is
 * never presented as live backend output.
 */

export const DEMO_SERVICE = "candidate-search-service";
export const DEMO_DEPLOYMENT_VERSION = "v1.5.0";
export const DEMO_INCIDENT_ID = "INC-2026-001";

// Timeline offsets exactly as defined in backend/app/spe/n_plus_one.py.
export const DEMO_TIMELINE = {
  t0: "Baseline traffic, nothing unusual",
  t1: "T0 + 30 min — deployment: candidate ranking now fetches per-candidate skill match details",
  t2: "T1 + 2 min — p99 latency begins climbing",
  t3: "T1 + 5 min — DB connection pool utilization begins climbing",
  t4: "T1 + 10 min — connection pool exhausted; timeouts/errors spike",
  end: "T0 + 60 min — degraded state persists through end of window",
};

export const DEMO_DEPLOYMENT = {
  version: DEMO_DEPLOYMENT_VERSION,
  service: DEMO_SERVICE,
  changedFiles: [
    "services/candidate_search/ranking.py",
    "services/candidate_search/skills_repository.py",
    "services/candidate_search/serializers.py",
  ],
  changeSummary:
    "Add per-candidate skill match scoring to search results. Ranking now fetches " +
    "detailed skill breakdown for each candidate in the result set before returning " +
    "the response.",
  timestamp: "00:30 UTC",
};

/** Baseline -> peak targets, exactly as defined in n_plus_one.py. */
export const DEMO_METRICS = {
  requestCount: { baseline: 130, peak: 150, unit: "" },
  dbQueryCount: { baseline: 390, peak: 8250, unit: "" }, // requestCount * queries-per-request (3 -> 55)
  latencyP99Ms: { baseline: 209, peak: 2270, unit: "ms" },
  dbConnectionUtilizationPct: { baseline: 20.1, peak: 95.7, unit: "%" },
  errorRatePct: { baseline: 0.2, peak: 22.0, unit: "%" },
};

export const DEMO_LOG_SAMPLES = {
  info: "candidate search request completed",
  warn: "database connection pool utilization high",
  errorTimeout: {
    type: "QueryTimeoutError",
    message: "timed out waiting for an available database connection",
  },
  errorPoolExhausted: {
    type: "ConnectionPoolExhaustedError",
    message: "no available connections in the database pool",
  },
  dbPoolSize: 20,
};

/** Findings text is representative of what each investigation agent
 * would report, styled after this project's real system prompts
 * (backend/app/agents/{logs,metrics,deployment}_investigation.py) —
 * grounded only in the facts above, never contradicting them. */
export const DEMO_FINDINGS = {
  logs: {
    summary:
      "Repeated ConnectionPoolExhaustedError and QueryTimeoutError entries beginning " +
      "shortly after 00:40 UTC, escalating in frequency through the end of the window.",
    reasoningSummary:
      "WARN-level 'pool utilization high' entries precede the first ERROR entries by " +
      "several minutes, and ERROR volume climbs steadily rather than spiking once.",
    confidence: 0.88,
  },
  metrics: {
    summary:
      `p99 latency rose from ~${DEMO_METRICS.latencyP99Ms.baseline}ms to ` +
      `~${DEMO_METRICS.latencyP99Ms.peak}ms, DB connection utilization from ` +
      `~${DEMO_METRICS.dbConnectionUtilizationPct.baseline}% to ` +
      `~${DEMO_METRICS.dbConnectionUtilizationPct.peak}%, and error rate from ` +
      `~${DEMO_METRICS.errorRatePct.baseline}% to ~${DEMO_METRICS.errorRatePct.peak}%, ` +
      "all within the ten minutes following the deployment.",
    reasoningSummary:
      "DB query count grew disproportionately to request count, and every degraded " +
      "metric's onset follows the same deployment timestamp in the same order: " +
      "latency, then connection utilization, then errors.",
    confidence: 0.91,
  },
  deployment: {
    summary: `${DEMO_SERVICE} ${DEMO_DEPLOYMENT_VERSION} deployed at ${DEMO_DEPLOYMENT.timestamp}, changing ranking, skill lookup, and serialization code.`,
    reasoningSummary:
      "This is the only deployment in the incident window, and its timing precedes " +
      "every other agent's observed degradation onset.",
    confidence: 0.95,
  },
};

/** Competing hypotheses, styled after this project's real RCA output.
 * Confidence values are representative of runs actually observed
 * against this scenario during development (see docs/SESSION_LOG.md). */
export const DEMO_HYPOTHESES = [
  {
    hypothesisId: "demo-hyp-1",
    description:
      "The v1.5.0 deployment introduced an N+1 query pattern in candidate ranking, " +
      "amplifying database load until connections were exhausted.",
    confidence: 0.9,
    reasoningSummary:
      "Query volume grew far faster than request volume immediately after the " +
      "deployment, and the deployment's own change summary describes fetching " +
      "per-candidate detail that was previously batched.",
    supportingEvidenceCount: 4,
    contradictingEvidenceCount: 0,
  },
  {
    hypothesisId: "demo-hyp-2",
    description: "Underlying database infrastructure degraded independently of the deployment.",
    confidence: 0.35,
    reasoningSummary:
      "Considered because connection saturation alone doesn't rule out infrastructure — " +
      "but there is no infrastructure alert or maintenance event in this window.",
    supportingEvidenceCount: 1,
    contradictingEvidenceCount: 2,
  },
  {
    hypothesisId: "demo-hyp-3",
    description: "An external dependency slowdown is causing request pile-up.",
    confidence: 0.15,
    reasoningSummary:
      "No external dependency calls appear in the retrieved log evidence for this service.",
    supportingEvidenceCount: 0,
    contradictingEvidenceCount: 2,
  },
];

export const DEMO_VERIFICATION = {
  status: "CONFIRMED" as const,
  confidence: 0.9,
  summary:
    `Confirmed: the ${DEMO_DEPLOYMENT_VERSION} deployment to ${DEMO_SERVICE} caused the incident.`,
  reasoningSummary:
    "Re-querying deployments and all four relevant metrics fresh confirms query volume " +
    "amplified well past 2x and connection utilization exceeded 90% after the deployment, " +
    "both temporally correlated with the same timestamp.",
};

export const DEMO_ACTION = {
  action: `Roll back the ${DEMO_DEPLOYMENT_VERSION} deployment for ${DEMO_SERVICE} to the previous stable version.`,
  rationale:
    "Verification confirmed the deployment as the root cause; every degraded metric " +
    "traces to its timestamp. Rolling back directly reverses the change.",
  riskLevel: "LOW" as const,
  expectedImpact: "Query volume, connection utilization, latency, and error rate return to baseline.",
  rollbackPlan: "If the rollback itself causes issues, redeploy the reverted version forward again.",
  requiresHumanApproval: true,
  confidence: 0.9,
};

/** The narrative must reflect the actual recorded decision — never
 * hardcode "approved", since the human can reject in Demo Replay too
 * (see ApprovalPanel.tsx). Mirrors how the real Final Report agent
 * grounds its narrative only in already-decided facts
 * (backend/app/agents/report.py). */
export function buildDemoReportNarrative(decision: "APPROVED" | "REJECTED", rejectionReason?: string | null): string {
  const decisionText =
    decision === "APPROVED"
      ? "a human approved the recommendation"
      : `a human rejected the recommendation${rejectionReason ? ` ("${rejectionReason}")` : ""}`;
  return (
    `Incident ${DEMO_INCIDENT_ID}: a high-severity incident was reported for ` +
    `${DEMO_SERVICE}. Investigation found the ${DEMO_DEPLOYMENT_VERSION} deployment at ` +
    `${DEMO_DEPLOYMENT.timestamp} introduced per-candidate skill match scoring, and all ` +
    "three investigation areas independently observed degradation beginning at that " +
    "same timestamp: rising p99 latency, climbing DB connection utilization, and " +
    "escalating connection-pool errors in the logs. Root cause analysis produced three " +
    "competing hypotheses; verification independently confirmed the N+1 query " +
    "amplification hypothesis at 90% confidence by re-querying deployments and metrics " +
    `directly. The Action Planner recommended rolling back the deployment (risk LOW), and ` +
    `${decisionText}. This incident is now resolved.`
  );
}
