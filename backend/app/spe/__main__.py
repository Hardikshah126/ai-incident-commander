"""Manual inspection entry point: `python -m app.spe` (from backend/, venv active).

Generates the N+1 scenario with default seed/start_time and prints a
summary of the deployment, a few representative log lines from each phase
of the timeline, and metric values at the start and end of the window --
useful for eyeballing that the generated evidence looks realistic and
correlated, without needing a debugger or a database.
"""

from app.spe.models import LogLevel, MetricName
from app.spe.n_plus_one import NPlusOneScenario


def main() -> None:
    scenario = NPlusOneScenario()

    print(f"Seed: {scenario.seed}")
    print(f"T0 (start):        {scenario.start_time.isoformat()}")
    print(f"T1 (deployment):    {scenario.deployment_time.isoformat()}")
    print(f"T2 (latency onset): {scenario.latency_onset_time.isoformat()}")
    print(f"T3 (db saturation): {scenario.db_saturation_time.isoformat()}")
    print(f"T4 (error onset):   {scenario.error_onset_time.isoformat()}")
    print(f"End:                {scenario.end_time.isoformat()}")

    print("\n--- Deployment ---")
    for d in scenario.query_deployments():
        print(f"{d.deployment_id}  {d.timestamp.isoformat()}  {d.service}  v{d.version}  {d.commit_sha[:12]}")
        print(f"  changed_files: {d.changed_files}")
        print(f"  change_summary: {d.change_summary}")

    print(f"\n--- Logs: {len(scenario.query_logs())} total ---")
    print("baseline (INFO, before deployment):")
    for e in scenario.query_logs(end=scenario.deployment_time)[:2]:
        print(f"  {e.timestamp.isoformat()}  {e.level}  {e.message}  {e.metadata}")
    print("degraded (ERROR, after error onset):")
    for e in scenario.query_logs(start=scenario.error_onset_time, level=LogLevel.ERROR)[:3]:
        print(f"  {e.timestamp.isoformat()}  {e.level}  {e.error_type}: {e.message}  {e.metadata}")

    print(f"\n--- Metrics: {len(scenario.query_metrics())} total ---")
    for metric_name in MetricName:
        baseline = scenario.query_metrics(
            metric_name=metric_name, end=scenario.deployment_time
        )[0]
        degraded = scenario.query_metrics(
            metric_name=metric_name, start=scenario.end_time
        )[-1]
        print(f"  {metric_name.value}: baseline={baseline.value}  degraded={degraded.value}")


if __name__ == "__main__":
    main()
