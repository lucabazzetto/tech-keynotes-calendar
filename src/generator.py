import json
import os
from typing import List
from icalendar import Calendar
from src.models import KeynoteEvent


def generate_ics(events: List[KeynoteEvent], output_path: str = "public/tech_events.ics"):
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    cal = Calendar()
    cal.add("prodid", "-//TechAndDataKeynotes//EN")
    cal.add("version", "2.0")
    cal.add("calscale", "GREGORIAN")
    cal.add("x-wr-calname", "Tech & Data Keynotes")
    cal.add("x-wr-caldesc", "Curated keynotes: Apple, Google, Samsung, OpenAI, AWS, Databricks, Snowflake, NVIDIA. Exact times & livestream links.")
    cal.add("x-wr-timezone", "UTC")
    cal.add("refresh-interval;value=duration", "PT6H")
    cal.add("x-published-ttl", "PT6H")

    for ev in events:
        cal.add_component(ev.to_ical_event())

    with open(output_path, "wb") as f:
        f.write(cal.to_ical())
    print(f"✅ Generated iCalendar feed: {output_path} ({len(events)} events)")


def generate_json(events: List[KeynoteEvent], output_path: str = "public/events.json"):
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    data = [e.to_dict() for e in events]
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    print(f"✅ Generated JSON API: {output_path}")


def generate_health(result, output_path: str = "public/health.json"):
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    serialized_leads = [
        {
            "title": lead["title"],
            "start_date": lead["start_date"].isoformat(),
            "end_date": lead["end_date"].isoformat(),
            "url": lead.get("url", ""),
        }
        for lead in result.uncovered_leads
    ]
    warnings = getattr(result, "warnings", [])
    payload = {
        "status": "degraded" if result.errors else "ok",
        "last_run_utc": result.ran_at.isoformat(),
        "events_count": len(result.events),
        "leads_count": len(serialized_leads),
        "errors_count": len(result.errors),
        "warnings_count": len(warnings),
        "errors": result.errors,
        "warnings": warnings,
        "leads": serialized_leads,
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"✅ Generated health report: {output_path} (status={payload['status']})")

