from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from dateutil import parser
import feedparser
import json
import os
import threading
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import yaml
from typing import Any, Callable, Dict, List, Optional, Tuple
from src.models import KeynoteEvent

KEYNOTE_KEYWORDS = [
    "keynote", "event", "unpacked", "special event", "livestream",
    "live:", "live :", "announcement", "launch", "devday", "summit", "reinvent", "gtc"
]

# Recaps and replays are uploaded videos, not scheduled broadcasts.
EXCLUDE_KEYWORDS = ["highlights", "recap", "replay", "in under", "in 10 minutes", "supercut"]

LIVE_DETAILS_MARKER = '"liveBroadcastDetails":'
INITIAL_DATA_MARKERS = ("var ytInitialData = ", 'window["ytInitialData"] = ')
YOUTUBE_CONSENT_COOKIES = {"SOCS": "CAESEwgDEgk1MzQzMjU2MTcaAmVuIAEaBgiA_LyaBg"}

DEFAULT_MAX_WORKERS = 5
DEFAULT_CACHE_PATH = ".cache/youtube_non_live.json"
NON_LIVE_CACHE_TTL_DAYS = 7


def build_http_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.8,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
    })
    session.cookies.update(YOUTUBE_CONSENT_COOKIES)
    return session


def _matches_keynote_title(title: str) -> bool:
    title_lower = title.lower()
    if not any(k in title_lower for k in KEYNOTE_KEYWORDS):
        return False
    if any(k in title_lower for k in EXCLUDE_KEYWORDS):
        return False
    return True


def _clean_title(title: str, company: str) -> str:
    """Avoid duplicating '{company}: ' when models.py already prefixes '[{company}] '."""
    stripped = title.strip()
    prefix = f"{company.strip()}:"
    if stripped.lower().startswith(prefix.lower()):
        remainder = stripped[len(prefix):].strip()
        if remainder:
            return remainder
    return stripped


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


def _extract_yt_initial_data(html: str) -> Optional[dict]:
    for marker in INITIAL_DATA_MARKERS:
        idx = html.find(marker)
        if idx != -1:
            start = html.find("{", idx + len(marker))
            if start != -1:
                try:
                    obj, _ = json.JSONDecoder().raw_decode(html, start)
                    return obj if isinstance(obj, dict) else None
                except ValueError:
                    return None
    return None


def _extract_renderer_title(renderer: dict) -> str:
    title_obj = renderer.get("title") or {}
    if isinstance(title_obj, str):
        return title_obj
    if "simpleText" in title_obj:
        return str(title_obj["simpleText"])
    runs = title_obj.get("runs") or []
    return "".join(str(r.get("text", "")) for r in runs if isinstance(r, dict))


def _walk_video_renderers(node: Any, out: List[dict]) -> None:
    if isinstance(node, dict):
        if "videoRenderer" in node and isinstance(node["videoRenderer"], dict):
            out.append(node["videoRenderer"])
        for v in node.values():
            _walk_video_renderers(v, out)
    elif isinstance(node, list):
        for item in node:
            _walk_video_renderers(item, out)


def parse_streams_tab_candidates(streams_html: str) -> List[dict]:
    """Extract upcoming or currently-live broadcast candidates from a channel's /streams tab HTML."""
    data = _extract_yt_initial_data(streams_html)
    if not data:
        return []

    renderers: List[dict] = []
    _walk_video_renderers(data, renderers)

    candidates: List[dict] = []
    seen: set = set()
    for vr in renderers:
        vid_id = vr.get("videoId")
        if not vid_id or vid_id in seen:
            continue

        upcoming = vr.get("upcomingEventData")
        start_ts: Optional[int] = None
        if isinstance(upcoming, dict) and upcoming.get("startTime"):
            try:
                start_ts = int(upcoming["startTime"])
            except (TypeError, ValueError):
                start_ts = None

        is_live = False
        is_upcoming = start_ts is not None

        for overlay in vr.get("thumbnailOverlays") or []:
            style = (overlay.get("thumbnailOverlayTimeStatusRenderer") or {}).get("style")
            if style == "LIVE":
                is_live = True
            elif style == "UPCOMING":
                is_upcoming = True

        for badge in vr.get("badges") or []:
            meta = badge.get("metadataBadgeRenderer") or {}
            if meta.get("style") == "BADGE_STYLE_TYPE_LIVE_NOW" or meta.get("label") == "LIVE":
                is_live = True

        if not (is_live or is_upcoming):
            continue

        title = _extract_renderer_title(vr)
        if not title:
            continue

        seen.add(vid_id)
        candidates.append({
            "video_id": vid_id,
            "title": title,
            "link": f"https://www.youtube.com/watch?v={vid_id}",
            "start_timestamp": start_ts,
            "is_live": is_live,
        })

    return candidates


def _fetch_live_details_checked(url: str, session: requests.Session) -> Tuple[bool, Optional[dict]]:
    resp = session.get(url, timeout=15)
    if resp.status_code != 200:
        return False, None
    return True, parse_live_details(resp.text)


def fetch_live_details(url: str, session: Optional[requests.Session] = None) -> Optional[dict]:
    sess = session or build_http_session()
    ok, details = _fetch_live_details_checked(url, sess)
    return details if ok else None


def load_non_live_cache(
    cache_path: Optional[str],
    now: datetime,
    ttl_days: int = NON_LIVE_CACHE_TTL_DAYS,
) -> Dict[str, float]:
    """Load non-expired non-live video IDs from disk."""
    if not cache_path or not os.path.isfile(cache_path):
        return {}
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return {}
    except (OSError, ValueError):
        return {}

    cutoff = now.timestamp() - ttl_days * 86400
    return {
        str(vid): float(ts)
        for vid, ts in raw.items()
        if isinstance(ts, (int, float)) and float(ts) >= cutoff
    }


def save_non_live_cache(cache_path: Optional[str], cache: Dict[str, float]) -> None:
    if not cache_path:
        return
    try:
        parent = os.path.dirname(cache_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{cache_path}.tmp.{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2, sort_keys=True)
        os.replace(tmp_path, cache_path)
    except OSError as e:
        print(f"Warning: could not persist YouTube cache {cache_path}: {e}")


def _build_youtube_event(
    vid_id: str,
    title: str,
    company: str,
    category: str,
    start_dt: datetime,
    duration_mins: int,
    link: str,
) -> KeynoteEvent:
    end_dt = start_dt + timedelta(minutes=duration_mins)
    return KeynoteEvent(
        uid=f"yt-{vid_id}",
        title=_clean_title(title, company),
        company=company,
        category=category,
        start_time=start_dt,
        end_time=end_dt,
        stream_url=link,
        description=(
            f"Scheduled live broadcast on the official {company} YouTube channel.\n"
            f"(Start time from YouTube's schedule; end time not published.)\n"
            f"Watch live at {link}"
        ),
        location="YouTube Live",
        source="youtube_live",
        source_url=link,
    )


def _check_single_channel(
    ch: dict,
    now: datetime,
    non_live_ids: set,
    session_factory: Callable[[], requests.Session],
    check_streams_tab: bool = True,
) -> Tuple[List[KeynoteEvent], List[str], List[str]]:
    """Fetch one channel's RSS feed (+ /streams tab) and return (events, new_non_live_ids, failures)."""
    ch_id = ch.get("id")
    ch_name = ch.get("name")
    company = ch.get("company", ch_name)
    category = ch.get("category", "Hardware & Consumer Tech")
    duration_mins = ch.get("default_duration_minutes", 120)

    sess = session_factory()
    events: List[KeynoteEvent] = []
    new_non_live: List[str] = []
    failures: List[str] = []
    candidates: Dict[str, dict] = {}

    # 1. RSS feed (fast, lightweight)
    feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={ch_id}"
    try:
        feed_resp = sess.get(feed_url, timeout=15)
        if feed_resp.status_code != 200:
            msg = f"youtube:{ch_name}: RSS HTTP {feed_resp.status_code}"
            print(f"Could not check YouTube channel {ch_name}: HTTP {feed_resp.status_code}")
            failures.append(msg)
        else:
            feed = feedparser.parse(feed_resp.content)
            for entry in feed.entries:
                title = getattr(entry, "title", "")
                if not _matches_keynote_title(title):
                    continue
                link = getattr(entry, "link", "")
                vid_id = getattr(entry, "yt_videoid", link.split("v=")[-1])
                if not vid_id:
                    continue
                candidates[vid_id] = {
                    "video_id": vid_id,
                    "title": title,
                    "link": link or f"https://www.youtube.com/watch?v={vid_id}",
                    "start_timestamp": None,
                    "is_live": False,
                }
    except Exception as err:
        msg = f"youtube:{ch_name}: {err}"
        print(f"Could not check YouTube channel {ch_name}: {err}")
        failures.append(msg)

    # 2. Best-effort /streams tab scan (catches scheduled lives pushed past the 15-video RSS window)
    if check_streams_tab and ch_id:
        streams_url = f"https://www.youtube.com/channel/{ch_id}/streams"
        try:
            streams_resp = sess.get(streams_url, timeout=15)
            if streams_resp.status_code == 200:
                for cand in parse_streams_tab_candidates(streams_resp.text):
                    if not _matches_keynote_title(cand["title"]):
                        continue
                    existing = candidates.get(cand["video_id"])
                    if existing is None or cand["start_timestamp"] is not None:
                        candidates[cand["video_id"]] = cand
        except Exception:
            # /streams is best-effort enrichment; RSS already tracks channel availability.
            pass

    # 3. Resolve schedule details for candidates
    for vid_id, cand in candidates.items():
        if cand["start_timestamp"] is not None:
            start_dt = datetime.fromtimestamp(cand["start_timestamp"], tz=timezone.utc)
            end_dt = start_dt + timedelta(minutes=duration_mins)
            if end_dt <= now and not cand["is_live"]:
                continue
            events.append(_build_youtube_event(
                vid_id=vid_id,
                title=cand["title"],
                company=company,
                category=category,
                start_dt=start_dt,
                duration_mins=duration_mins,
                link=cand["link"],
            ))
            continue

        if vid_id in non_live_ids:
            continue

        try:
            ok, details = _fetch_live_details_checked(cand["link"], sess)
        except Exception:
            continue

        if not ok:
            # Do not cache transient HTTP failures as non-live.
            continue

        if not details or not details.get("startTimestamp"):
            new_non_live.append(vid_id)
            continue
        if details.get("endTimestamp") and not details.get("isLiveNow"):
            new_non_live.append(vid_id)
            continue

        start_dt = parser.parse(details["startTimestamp"])
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        end_dt = start_dt + timedelta(minutes=duration_mins)
        if end_dt <= now and not details.get("isLiveNow"):
            new_non_live.append(vid_id)
            continue

        events.append(_build_youtube_event(
            vid_id=vid_id,
            title=cand["title"],
            company=company,
            category=category,
            start_dt=start_dt,
            duration_mins=duration_mins,
            link=cand["link"],
        ))

    return events, new_non_live, failures


def check_youtube_streams(
    config_path: str = "config/sources.yaml",
    now: Optional[datetime] = None,
    errors: Optional[List[str]] = None,
    warnings: Optional[List[str]] = None,
    session: Optional[requests.Session] = None,
    cache_path: Optional[str] = DEFAULT_CACHE_PATH,
    max_workers: Optional[int] = None,
    check_streams_tab: bool = True,
) -> List[KeynoteEvent]:
    """Return only upcoming or in-progress scheduled live streams, timed by YouTube's own schedule."""
    now = now or datetime.now(timezone.utc)
    events: List[KeynoteEvent] = []
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    except Exception as e:
        msg = f"youtube: error reading {config_path}: {e}"
        print(msg)
        if errors is not None:
            errors.append(msg)
        return events

    channels = cfg.get("youtube_channels", []) or []
    if not channels:
        return events

    cache = load_non_live_cache(cache_path, now=now)
    initial_cache_keys = set(cache.keys())
    non_live_ids = set(cache.keys())
    channel_failures: List[str] = []

    created_sessions: List[requests.Session] = []
    sessions_lock = threading.Lock()
    thread_local = threading.local()

    if session is not None:
        session_factory: Callable[[], requests.Session] = lambda: session
        workers = max_workers if max_workers is not None else 1
    else:
        def _thread_session() -> requests.Session:
            sess = getattr(thread_local, "session", None)
            if sess is None:
                sess = build_http_session()
                thread_local.session = sess
                with sessions_lock:
                    created_sessions.append(sess)
            return sess

        session_factory = _thread_session
        workers = max_workers if max_workers is not None else DEFAULT_MAX_WORKERS

    workers = max(1, min(workers, len(channels)))

    def _run_ch(ch: dict):
        return _check_single_channel(
            ch=ch,
            now=now,
            non_live_ids=non_live_ids,
            session_factory=session_factory,
            check_streams_tab=check_streams_tab,
        )

    try:
        if workers == 1:
            results = [_run_ch(ch) for ch in channels]
        else:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                results = list(executor.map(_run_ch, channels))
    finally:
        for sess in created_sessions:
            sess.close()

    now_ts = now.timestamp()
    cache_changed = False
    for ch_events, new_non_live, ch_failures in results:
        events.extend(ch_events)
        channel_failures.extend(ch_failures)
        for vid_id in new_non_live:
            if vid_id not in cache:
                cache[vid_id] = now_ts
                cache_changed = True

    if cache_changed or (cache_path and os.path.isfile(cache_path) and set(cache.keys()) != initial_cache_keys):
        save_non_live_cache(cache_path, cache)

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
