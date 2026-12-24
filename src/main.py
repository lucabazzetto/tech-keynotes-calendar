import os
from src.pipeline import PipelineResult, run_pipeline_with_report
from src.generator import generate_ics, generate_json, generate_health


def _has_valid_ics(path: str) -> bool:
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return "BEGIN:VCALENDAR" in f.read(1024)
    except OSError:
        return False


def publish_outputs(result: PipelineResult, dist_dir: str = "public") -> bool:
    """Write feed and health artifacts. Returns False if circuit breaker preserved existing feed."""
    os.makedirs(dist_dir, exist_ok=True)
    ics_path = os.path.join(dist_dir, "tech_events.ics")
    json_path = os.path.join(dist_dir, "events.json")
    health_path = os.path.join(dist_dir, "health.json")

    if result.is_degraded and not result.events and _has_valid_ics(ics_path):
        print("⚠️ Circuit breaker tripped: critical errors with 0 events; keeping existing feed files.")
        generate_health(result, health_path)
        return False

    if not result.events:
        # Still publish when healthy: an empty feed is correct, stale events are not.
        print("⚠️ Warning: No confirmed upcoming events found.")

    generate_ics(result.events, ics_path)
    generate_json(result.events, json_path)
    generate_health(result, health_path)
    return True


def main(dist_dir: str = "public"):
    print("==================================================")
    print("🚀 Tech & Data Engineering Keynote Pipeline Starting")
    print("==================================================")

    result = run_pipeline_with_report()
    publish_outputs(result, dist_dir=dist_dir)

    print("==================================================")
    print(
        f"✨ Pipeline completed! {len(result.events)} events, "
        f"{len(result.uncovered_leads)} leads, "
        f"{len(result.warnings)} warnings, {len(result.errors)} errors."
    )
    print("==================================================")


if __name__ == "__main__":
    main()
