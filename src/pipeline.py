from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import re
from dateutil import parser
from typing import List, Optional, Set
from src.models import KeynoteEvent
from src.extractors.curated import load_curated_events, load_watchlist
from src.extractors.techmeme import load_techmeme_leads
from src.extractors.youtube import check_youtube_streams

# A curated keynote and a YouTube stream of the same company starting this close are one event.
SAME_EVENT_WINDOW = timedelta(hours=2)

# Bidirectional alias groups used to match Techmeme lead titles against known events/watchlist.
COMPANY_ALIAS_GROUPS = (
    ("aws", "amazon web services", "amazon"),
    ("apache airflow", "airflow", "astronomer"),
    ("google cloud", "gcp"),
    ("google", "made by google"),
    ("samsung", "galaxy"),
    ("apple", "wwdc"),
    ("meta", "facebook"),
    ("nvidia", "gtc"),
    ("anthropic", "claude"),
    ("snowflake", "snowflake inc"),
    ("oracle", "cloudworld"),
    ("microsoft", "msft"),
)


@dataclass
class PipelineResult:
    events: List[KeynoteEvent] = field(default_factory=list)
    uncovered_leads: List[dict] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    ran_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def is_degraded(self) -> bool:
        return bool(self.errors)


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


def _normalize_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _company_aliases(company: str) -> Set[str]:
    norm = _normalize_text(company)
    aliases = {norm} if norm else set()
    for group in COMPANY_ALIAS_GROUPS:
        normalized_group = {_normalize_text(item) for item in group}
        if norm in normalized_group:
            aliases.update(normalized_group)
    return aliases


def _title_matches_company(title: str, company: str) -> bool:
    norm_title = f" {_normalize_text(title)} "
    return any(f" {alias} " in norm_title for alias in _company_aliases(company))


def find_unverified_leads(
    leads: List[dict],
    events: List[KeynoteEvent],
    watchlist: List[dict],
    today: Optional[date] = None,
) -> List[dict]:
    """Return Techmeme leads that no confirmed event or watchlist entry covers yet."""
    known = [(e.company, e.start_time.date(), e.end_time.date()) for e in events]
    known += [(w["company"], _as_date(w["start_date"]), _as_date(w["end_date"])) for w in watchlist]
    slack = timedelta(days=2)
    today = today or datetime.now(timezone.utc).date()

    return [
        lead for lead in leads
        if lead["end_date"] >= today
        and not any(
            _title_matches_company(lead["title"], company)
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
    warnings: List[str] = []
    ran_at = datetime.now(timezone.utc)

    print("▶ Fetching curated keynotes registry (official sources only)...")
    curated = load_curated_events(now=ran_at, errors=errors)
    print(f"  Loaded {len(curated)} upcoming confirmed events.")

    print("▶ Checking official YouTube channels for scheduled live streams...")
    yt_events = check_youtube_streams(now=ran_at, errors=errors, warnings=warnings)
    print(f"  Loaded {len(yt_events)} scheduled YouTube broadcasts.")

    final_events = merge_and_deduplicate(curated + yt_events)
    print(f"Final deduplicated events: {len(final_events)}")

    print("▶ Checking Techmeme for leads...")
    raw_leads = load_techmeme_leads(errors=errors, warnings=warnings)
    uncovered = report_unverified_leads(raw_leads, final_events, load_watchlist())

    return PipelineResult(
        events=final_events,
        uncovered_leads=uncovered,
        errors=errors,
        warnings=warnings,
        ran_at=ran_at,
    )


def run_pipeline() -> List[KeynoteEvent]:
    return run_pipeline_with_report().events
