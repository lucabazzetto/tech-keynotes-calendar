from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from dateutil import parser
from typing import List
from src.models import KeynoteEvent
from src.extractors.curated import load_curated_events, load_watchlist
from src.extractors.techmeme import load_techmeme_leads
from src.extractors.youtube import check_youtube_streams

# A curated keynote and a YouTube stream of the same company starting this close are one event.
SAME_EVENT_WINDOW = timedelta(hours=2)


@dataclass
class PipelineResult:
    events: List[KeynoteEvent] = field(default_factory=list)
    uncovered_leads: List[dict] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    ran_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def merge_and_deduplicate(all_events: List[KeynoteEvent]) -> List[KeynoteEvent]:
    curated = [e for e in all_events if e.source == "curated_registry"]
    others = [e for e in all_events if e.source != "curated_registry"]

    deduped = list(curated)
    for ev in others:
        match = next((
            c for c in deduped
            if c.company.lower() == ev.company.lower()
            and abs(c.start_time - ev.start_time) <= SAME_EVENT_WINDOW
        ), None)
        if match is None:
            deduped.append(ev)
        elif "youtube.com/watch" in ev.stream_url and "youtube.com/watch" not in match.stream_url:
            match.stream_url = ev.stream_url

    deduped.sort(key=lambda x: x.start_time)
    return deduped


def _as_date(value) -> date:
    return value if isinstance(value, date) else parser.parse(str(value)).date()


def find_unverified_leads(leads: List[dict], events: List[KeynoteEvent], watchlist: List[dict]) -> List[dict]:
    """Return Techmeme leads that no confirmed event or watchlist entry covers yet."""
    known = [(e.company.lower(), e.start_time.date(), e.end_time.date()) for e in events]
    known += [(w["company"].lower(), _as_date(w["start_date"]), _as_date(w["end_date"])) for w in watchlist]
    slack = timedelta(days=2)
    today = datetime.now(timezone.utc).date()

    return [
        lead for lead in leads
        if lead["end_date"] >= today
        and not any(
            company in lead["title"].lower()
            and lead["start_date"] <= end + slack and lead["end_date"] >= start - slack
            for company, start, end in known
        )
    ]


def report_unverified_leads(leads: List[dict], events: List[KeynoteEvent], watchlist: List[dict]) -> List[dict]:
    """Print and return Techmeme leads needing official verification."""
    uncovered = find_unverified_leads(leads, events, watchlist)
    if uncovered:
        print("ℹ Techmeme leads needing official verification (not published):")
        for lead in uncovered:
            print(f"    - {lead['start_date']} → {lead['end_date']}  {lead['title']}  {lead['url']}")
    return uncovered


def run_pipeline_with_report() -> PipelineResult:
    errors: List[str] = []
    ran_at = datetime.now(timezone.utc)

    print("▶ Fetching curated keynotes registry (official sources only)...")
    curated = load_curated_events(now=ran_at, errors=errors)
    print(f"  Loaded {len(curated)} upcoming confirmed events.")

    print("▶ Checking official YouTube channels for scheduled live streams...")
    yt_events = check_youtube_streams(now=ran_at, errors=errors)
    print(f"  Loaded {len(yt_events)} scheduled YouTube broadcasts.")

    final_events = merge_and_deduplicate(curated + yt_events)
    print(f"Final deduplicated events: {len(final_events)}")

    print("▶ Checking Techmeme for leads...")
    raw_leads = load_techmeme_leads(errors=errors)
    uncovered = report_unverified_leads(raw_leads, final_events, load_watchlist())

    return PipelineResult(
        events=final_events,
        uncovered_leads=uncovered,
        errors=errors,
        ran_at=ran_at,
    )


def run_pipeline() -> List[KeynoteEvent]:
    return run_pipeline_with_report().events
