from datetime import datetime, timedelta, timezone
from dateutil import parser
import feedparser
import json
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import yaml
from typing import List, Optional
from src.models import KeynoteEvent

KEYNOTE_KEYWORDS = [
    "keynote", "event", "unpacked", "special event", "livestream",
    "live:", "live :", "announcement", "launch", "devday", "summit", "reinvent", "gtc"
]

# Recaps and replays are uploaded videos, not scheduled broadcasts.
EXCLUDE_KEYWORDS = ["highlights", "recap", "replay", "in under", "in 10 minutes", "supercut"]

LIVE_DETAILS_MARKER = '"liveBroadcastDetails":'
YOUTUBE_CONSENT_COOKIES = {"SOCS": "CAESEwgDEgk1MzQzMjU2MTcaAmVuIAEaBgiA_LyaBg"}


def build_http_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
    })
    session.cookies.update(YOUTUBE_CONSENT_COOKIES)
    return session


def parse_live_details(watch_html: str) -> Optional[dict]:
    """Extract YouTube's liveBroadcastDetails JSON object (supports nested objects)."""
    idx = watch_html.find(LIVE_DETAILS_MARKER)
    if idx == -1:
        return None
    start = watch_html.find("{", idx + len(LIVE_DETAILS_MARKER))
    if start == -1:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(watch_html, start)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def fetch_live_details(url: str, session: Optional[requests.Session] = None) -> Optional[dict]:
    sess = session or build_http_session()
    resp = sess.get(url, timeout=15)
    if resp.status_code != 200:
        return None
    return parse_live_details(resp.text)


def check_youtube_streams(
    config_path: str = "config/sources.yaml",
    now: Optional[datetime] = None,
    errors: Optional[List[str]] = None,
    warnings: Optional[List[str]] = None,
    session: Optional[requests.Session] = None,
) -> List[KeynoteEvent]:
    """Return only upcoming or in-progress scheduled live streams, timed by YouTube's own schedule."""
    now = now or datetime.now(timezone.utc)
    events = []
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except Exception as e:
        msg = f"youtube: error reading {config_path}: {e}"
        print(msg)
        if errors is not None:
            errors.append(msg)
        return events

    sess = session or build_http_session()
    channels = cfg.get("youtube_channels", []) or []
    channel_failures: List[str] = []

    for ch in channels:
        ch_id = ch.get("id")
        ch_name = ch.get("name")
        company = ch.get("company", ch_name)
        category = ch.get("category", "Hardware & Consumer Tech")
        duration_mins = ch.get("default_duration_minutes", 120)

        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={ch_id}"
        try:
            feed_resp = sess.get(feed_url, timeout=15)
            if feed_resp.status_code != 200:
                msg = f"youtube:{ch_name}: RSS HTTP {feed_resp.status_code}"
                print(f"Could not check YouTube channel {ch_name}: HTTP {feed_resp.status_code}")
                channel_failures.append(msg)
                continue

            feed = feedparser.parse(feed_resp.content)
            for entry in feed.entries:
                title = entry.title
                title_lower = title.lower()
                if not any(k in title_lower for k in KEYNOTE_KEYWORDS):
                    continue
                if any(k in title_lower for k in EXCLUDE_KEYWORDS):
                    continue

                details = fetch_live_details(entry.link, session=sess)
                if not details or not details.get("startTimestamp"):
                    continue  # regular upload, not a scheduled broadcast
                if details.get("endTimestamp") and not details.get("isLiveNow"):
                    continue  # broadcast already finished

                start_dt = parser.parse(details["startTimestamp"])
                if start_dt.tzinfo is None:
                    start_dt = start_dt.replace(tzinfo=timezone.utc)
                end_dt = start_dt + timedelta(minutes=duration_mins)
                if end_dt <= now and not details.get("isLiveNow"):
                    continue

                vid_id = getattr(entry, "yt_videoid", entry.link.split("v=")[-1])
                events.append(KeynoteEvent(
                    uid=f"yt-{vid_id}",
                    title=f"{company}: {title}",
                    company=company,
                    category=category,
                    start_time=start_dt,
                    end_time=end_dt,
                    stream_url=entry.link,
                    description=(
                        f"Scheduled live broadcast on the official {company} YouTube channel.\n"
                        f"(Start time from YouTube's schedule; end time not published.)\n"
                        f"Watch live at {entry.link}"
                    ),
                    location=f"YouTube Live - {entry.link}",
                    source="youtube_live",
                    source_url=entry.link,
                ))
        except Exception as err:
            msg = f"youtube:{ch_name}: {err}"
            print(f"Could not check YouTube channel {ch_name}: {err}")
            channel_failures.append(msg)

    if channel_failures:
        if len(channels) > 0 and len(channel_failures) * 2 >= len(channels):
            if errors is not None:
                errors.append(
                    f"youtube: mass failure ({len(channel_failures)}/{len(channels)} channels failed)"
                )
                errors.extend(channel_failures)
        elif warnings is not None:
            warnings.extend(channel_failures)
        elif errors is not None:
            errors.extend(channel_failures)

    return events
