import os
from src.pipeline import run_pipeline_with_report
from src.generator import generate_ics, generate_json, generate_html, generate_health


def main():
    print("==================================================")
    print("🚀 Tech & Data Engineering Keynote Pipeline Starting")
    print("==================================================")

    result = run_pipeline_with_report()
    events = result.events

    if not events:
        # Still publish: an empty feed is correct, stale events are not.
        print("⚠️ Warning: No confirmed upcoming events found.")

    dist_dir = "public"
    os.makedirs(dist_dir, exist_ok=True)

    generate_ics(events, os.path.join(dist_dir, "tech_events.ics"))
    generate_json(events, os.path.join(dist_dir, "events.json"))
    generate_html(events, os.path.join(dist_dir, "index.html"))
    generate_health(result, os.path.join(dist_dir, "health.json"))

    print("==================================================")
    print(f"✨ Pipeline completed! {len(events)} events, {len(result.uncovered_leads)} leads, {len(result.errors)} errors.")
    print("==================================================")


if __name__ == "__main__":
    main()
