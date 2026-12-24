import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock
import yaml
from icalendar import Calendar
from src.models import KeynoteEvent, VALID_CATEGORIES
from src.extractors.curated import load_curated_events
from src.extractors.techmeme import load_techmeme_leads
from src.extractors.youtube import (
    check_youtube_streams,
    parse_live_details,
    parse_streams_tab_candidates,
)
from src.manage import cmd_add_channel, cmd_add_event
from src.pipeline import PipelineResult, find_unverified_leads, merge_and_deduplicate
from src.generator import generate_ics, generate_health
from src.main import publish_outputs


class TestKeynotePipeline(unittest.TestCase):
    def test_config_categories_match_schema(self):
        with open("config/sources.yaml", "r", encoding="utf-8") as f:
            sources = yaml.safe_load(f)
        for ch in sources.get("youtube_channels", []):
            self.assertIn(ch["category"], VALID_CATEGORIES, f"Invalid category in sources.yaml: {ch['name']}")
            self.assertIsInstance(ch["default_duration_minutes"], int)
            for dead_key in ("canonical_time", "canonical_tz", "livestream_hub"):
                self.assertNotIn(dead_key, ch, f"Unused field {dead_key} still in sources.yaml: {ch['name']}")

        with open("config/curated_events.yaml", "r", encoding="utf-8") as f:
            curated = yaml.safe_load(f)
        for ev in curated.get("events", []) or []:
            self.assertIn(ev["category"], VALID_CATEGORIES, f"Invalid category in curated_events.yaml: {ev['uid']}")
        for item in curated.get("watchlist", []) or []:
            for req in ("name", "company", "start_date", "end_date", "source_url"):
                self.assertTrue(item.get(req), f"Missing {req} in watchlist entry: {item}")
            self.assertTrue(item["source_url"].startswith("http"))

    def test_curated_events_loading(self):
        errors = []
        events = load_curated_events(
            "config/curated_events.yaml",
            now=datetime(2026, 12, 24, tzinfo=timezone.utc),
            errors=errors,
        )
        self.assertEqual(errors, [])
        self.assertIsInstance(events, list)
        for ev in events:
            self.assertIsNotNone(ev.start_time.tzinfo)
            self.assertIsNotNone(ev.end_time.tzinfo)
            self.assertGreater(ev.end_time, ev.start_time)
            self.assertTrue(ev.stream_url.startswith("http"))
            self.assertTrue(ev.source_url.startswith("http"))

    def test_curated_rejects_unconfirmed_and_past_events(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "test_curated.yaml")
            with open(path, "w", encoding="utf-8") as f:
                f.write(
                    "events:\n"
                    "- {uid: a, title: No Source, company: X, start_time: '2030-01-01T10:00:00-08:00', stream_url: 'https://x'}\n"
                    "- {uid: b, title: Past, company: X, start_time: '2020-01-01T10:00:00-08:00', stream_url: 'https://x', source_url: 'https://x'}\n"
                    "- {uid: c, title: Good, company: X, start_time: '2030-01-01T10:00:00-08:00', stream_url: 'https://x', source_url: 'https://x'}\n"
                )
            events = load_curated_events(path)
        self.assertEqual([e.uid for e in events], ["c"])
        self.assertEqual(events[0].end_time - events[0].start_time, timedelta(minutes=60))

    def test_youtube_live_details_parsing_simple_and_nested(self):
        html = 'x"liveBroadcastDetails":{"isLiveNow":false,"startTimestamp":"2026-10-28T16:00:00+00:00"},"y"'
        self.assertEqual(parse_live_details(html)["startTimestamp"], "2026-10-28T16:00:00+00:00")

        nested = 'x"liveBroadcastDetails":{"isLiveNow":false,"meta":{"nested":true},"startTimestamp":"2027-03-14T18:00:00Z"},"y"'
        self.assertEqual(parse_live_details(nested)["startTimestamp"], "2027-03-14T18:00:00Z")
        self.assertIsNone(parse_live_details("<html>regular upload</html>"))

    def test_techmeme_filtering_and_allday_end_date(self):
        ics_bytes = (
            b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
            b"BEGIN:VEVENT\r\nSUMMARY:Apple Event 2027\r\nDTSTART;VALUE=DATE:20270910\r\nDTEND;VALUE=DATE:20270912\r\nURL:https://apple.com\r\nEND:VEVENT\r\n"
            b"BEGIN:VEVENT\r\nSUMMARY:Apple Q3 Earnings Call\r\nDTSTART;VALUE=DATE:20270801\r\nDTEND;VALUE=DATE:20270802\r\nEND:VEVENT\r\n"
            b"END:VCALENDAR\r\n"
        )
        mock_session = MagicMock()
        mock_resp = MagicMock(status_code=200, content=ics_bytes)
        mock_session.get.return_value = mock_resp

        leads = load_techmeme_leads("config/sources.yaml", session=mock_session)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["title"], "Apple Event 2027")
        self.assertEqual(leads[0]["start_date"], date(2027, 9, 10))
        self.assertEqual(leads[0]["end_date"], date(2027, 9, 11))

    def _event(self, uid, source, start, url="https://example.com"):
        return KeynoteEvent(
            uid=uid, title=uid, company="GitHub", category="Software & Dev Tools",
            start_time=start, end_time=start + timedelta(hours=1),
            stream_url=url, description="", source=source,
        )

    def test_merge_keeps_distinct_days_and_merges_same_stream(self):
        day1 = datetime(2026, 10, 28, 16, 0, tzinfo=timezone.utc)
        curated = self._event("cur", "curated_registry", day1)
        yt_same = self._event("yt1", "youtube_live", day1, "https://www.youtube.com/watch?v=abc")
        yt_other = self._event("yt2", "youtube_live", day1 + timedelta(days=1))
        merged = merge_and_deduplicate([curated, yt_same, yt_other])
        self.assertEqual([e.uid for e in merged], ["cur", "yt2"])
        self.assertEqual(merged[0].stream_url, "https://www.youtube.com/watch?v=abc")

    def test_ical_generation_validation_and_determinism(self):
        start = datetime(2027, 6, 10, 17, 0, tzinfo=timezone.utc)
        end = start + timedelta(hours=2)
        ev = KeynoteEvent(
            uid="test-unit-1",
            title="Test Keynote",
            company="Apple",
            category="Hardware & Consumer Tech",
            start_time=start,
            end_time=end,
            stream_url="https://example.com/stream",
            description="Unit test description",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            ics1 = os.path.join(tmpdir, "cal1.ics")
            ics2 = os.path.join(tmpdir, "cal2.ics")
            generate_ics([ev], ics1)
            generate_ics([ev], ics2)

            with open(ics1, "rb") as f1, open(ics2, "rb") as f2:
                b1, b2 = f1.read(), f2.read()
            self.assertEqual(b1, b2)

            cal = Calendar.from_ical(b1)
            events_found = [c for c in cal.walk() if c.name == "VEVENT"]
            self.assertEqual(len(events_found), 1)
            v = events_found[0]
            self.assertEqual(str(v.get("uid")), "test-unit-1@tech-keynotes-calendar")
            self.assertEqual(str(v.get("summary")), "[Apple] Test Keynote")
            self.assertEqual(str(v.get("url")), "https://example.com/stream")
            self.assertIsInstance(v.get("dtstart").dt, datetime)

    def test_health_json_generation(self):
        res = PipelineResult(
            events=[],
            uncovered_leads=[{"title": "Lead 1", "start_date": date(2027, 1, 5), "end_date": date(2027, 1, 6), "url": "https://x"}],
            errors=["youtube: mass failure (8/15 channels failed)"],
            warnings=["techmeme: HTTP 503"],
            ran_at=datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            health_path = os.path.join(tmpdir, "health.json")
            generate_health(res, health_path)
            with open(health_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        self.assertEqual(data["status"], "degraded")
        self.assertEqual(data["errors_count"], 1)
        self.assertEqual(data["warnings_count"], 1)
        self.assertEqual(data["leads_count"], 1)

    def test_health_status_ok_with_isolated_warnings(self):
        res = PipelineResult(
            events=[],
            uncovered_leads=[],
            errors=[],
            warnings=["youtube:Apple: RSS HTTP 503", "techmeme: HTTP 502"],
            ran_at=datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            health_path = os.path.join(tmpdir, "health.json")
            generate_health(res, health_path)
            with open(health_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["errors_count"], 0)
        self.assertEqual(data["warnings_count"], 2)

    def test_youtube_failure_threshold_warning_vs_critical(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "sources.yaml")
            with open(cfg_path, "w", encoding="utf-8") as f:
                yaml.safe_dump({
                    "youtube_channels": [
                        {"id": "UC1", "name": "Ch1", "company": "C1"},
                        {"id": "UC2", "name": "Ch2", "company": "C2"},
                        {"id": "UC3", "name": "Ch3", "company": "C3"},
                        {"id": "UC4", "name": "Ch4", "company": "C4"},
                    ]
                }, f)

            empty_rss = b"<feed xmlns='http://www.w3.org/2005/Atom'></feed>"
            # 1 of 4 fails (<50%) -> warning only, no critical error
            mock_session = MagicMock()
            mock_session.get.side_effect = [
                MagicMock(status_code=503, content=b""),
                MagicMock(status_code=200, content=empty_rss),
                MagicMock(status_code=200, content=empty_rss),
                MagicMock(status_code=200, content=empty_rss),
            ]
            errors, warnings = [], []
            check_youtube_streams(
                cfg_path, errors=errors, warnings=warnings,
                session=mock_session, cache_path=None, check_streams_tab=False,
            )
            self.assertEqual(errors, [])
            self.assertEqual(len(warnings), 1)

            # 2 of 4 fail (>=50%) -> critical mass failure error
            mock_session.get.side_effect = [
                MagicMock(status_code=503, content=b""),
                MagicMock(status_code=429, content=b""),
                MagicMock(status_code=200, content=empty_rss),
                MagicMock(status_code=200, content=empty_rss),
            ]
            errors, warnings = [], []
            check_youtube_streams(
                cfg_path, errors=errors, warnings=warnings,
                session=mock_session, cache_path=None, check_streams_tab=False,
            )
            self.assertTrue(any("mass failure" in e for e in errors))
            self.assertEqual(warnings, [])

    def test_techmeme_http_error_is_warning(self):
        mock_session = MagicMock()
        mock_session.get.return_value = MagicMock(status_code=503, content=b"")
        errors, warnings = [], []
        leads = load_techmeme_leads("config/sources.yaml", errors=errors, warnings=warnings, session=mock_session)
        self.assertEqual(leads, [])
        self.assertEqual(errors, [])
        self.assertEqual(warnings, ["techmeme: HTTP 503"])

    def test_circuit_breaker_preserves_valid_feed_on_critical_empty_run(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ics_path = os.path.join(tmpdir, "tech_events.ics")
            json_path = os.path.join(tmpdir, "events.json")
            health_path = os.path.join(tmpdir, "health.json")
            existing_ics = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nSUMMARY:Existing\r\nEND:VCALENDAR\r\n"
            with open(ics_path, "wb") as f:
                f.write(existing_ics)
            with open(json_path, "w", encoding="utf-8") as f:
                f.write('[{"uid": "existing"}]')

            degraded_empty = PipelineResult(
                events=[],
                errors=["curated: error loading config/curated_events.yaml: boom"],
                ran_at=datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc),
            )
            wrote_feed = publish_outputs(degraded_empty, dist_dir=tmpdir)
            self.assertFalse(wrote_feed)
            with open(ics_path, "rb") as f:
                self.assertEqual(f.read(), existing_ics)
            with open(json_path, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), '[{"uid": "existing"}]')
            with open(health_path, "r", encoding="utf-8") as f:
                health = json.load(f)
            self.assertEqual(health["status"], "degraded")

            # Healthy empty run SHOULD overwrite the feed (stale events must not remain)
            healthy_empty = PipelineResult(
                events=[],
                errors=[],
                warnings=["youtube:Apple: RSS HTTP 503"],
                ran_at=datetime(2026, 12, 24, 13, 0, tzinfo=timezone.utc),
            )
            wrote_feed = publish_outputs(healthy_empty, dist_dir=tmpdir)
            self.assertTrue(wrote_feed)
            with open(json_path, "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f), [])
            with open(health_path, "r", encoding="utf-8") as f:
                health = json.load(f)
            self.assertEqual(health["status"], "ok")

    def test_find_unverified_leads_with_company_aliases(self):
        today = date(2027, 1, 1)
        events = [
            KeynoteEvent(
                uid="airflow-2027",
                title="Airflow Summit Opening Keynote",
                company="Apache Airflow",
                category="Data & Cloud Infrastructure",
                start_time=datetime(2027, 10, 10, 16, 0, tzinfo=timezone.utc),
                end_time=datetime(2027, 10, 10, 18, 0, tzinfo=timezone.utc),
                stream_url="https://example.com",
                description="",
            )
        ]
        watchlist = [
            {"company": "AWS", "start_date": "2027-11-29", "end_date": "2027-12-03"},
            {"company": "Meta", "start_date": "2027-09-20", "end_date": "2027-09-21"},
        ]
        leads = [
            {
                "title": "Amazon Web Services re:Invent 2027",
                "start_date": date(2027, 11, 30),
                "end_date": date(2027, 12, 4),
                "url": "https://aws.amazon.com/reinvent",
            },
            {
                "title": "Airflow Summit 2027",
                "start_date": date(2027, 10, 10),
                "end_date": date(2027, 10, 12),
                "url": "https://airflowsummit.org",
            },
            {
                "title": "Metadata Conference 2027",
                "start_date": date(2027, 9, 20),
                "end_date": date(2027, 9, 21),
                "url": "https://metadata.example.com",
            },
            {
                "title": "OpenAI DevDay 2027",
                "start_date": date(2027, 10, 5),
                "end_date": date(2027, 10, 5),
                "url": "https://openai.com",
            },
        ]
        uncovered = find_unverified_leads(leads, events, watchlist, today=today)
        self.assertEqual(
            [l["title"] for l in uncovered],
            ["Metadata Conference 2027", "OpenAI DevDay 2027"],
        )

    def test_youtube_end_to_end_no_title_or_location_duplication(self):
        rss_xml = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">'
            b'<entry>'
            b'<yt:videoId>vidLive1</yt:videoId>'
            b'<title>Apple: WWDC 2027 Keynote</title>'
            b'<link rel="alternate" href="https://www.youtube.com/watch?v=vidLive1"/>'
            b'</entry>'
            b'<entry>'
            b'<yt:videoId>vidLive2</yt:videoId>'
            b'<title>Special Event Livestream</title>'
            b'<link rel="alternate" href="https://www.youtube.com/watch?v=vidLive2"/>'
            b'</entry>'
            b'</feed>'
        )
        watch_html_1 = '"liveBroadcastDetails":{"isLiveNow":false,"startTimestamp":"2027-06-07T17:00:00Z"}'
        watch_html_2 = '"liveBroadcastDetails":{"isLiveNow":false,"startTimestamp":"2027-09-09T17:00:00Z"}'

        def fake_get(url, timeout=15):
            if "feeds/videos.xml" in url:
                return MagicMock(status_code=200, content=rss_xml)
            if "vidLive1" in url:
                return MagicMock(status_code=200, text=watch_html_1)
            if "vidLive2" in url:
                return MagicMock(status_code=200, text=watch_html_2)
            return MagicMock(status_code=200, text="")

        mock_session = MagicMock()
        mock_session.get.side_effect = fake_get

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "sources.yaml")
            with open(cfg_path, "w", encoding="utf-8") as f:
                yaml.safe_dump({
                    "youtube_channels": [{
                        "id": "UC_APPLE",
                        "name": "Apple",
                        "company": "Apple",
                        "category": "Hardware & Consumer Tech",
                        "default_duration_minutes": 120,
                    }]
                }, f)

            events = check_youtube_streams(
                cfg_path,
                now=datetime(2027, 1, 1, tzinfo=timezone.utc),
                session=mock_session,
                cache_path=None,
                check_streams_tab=False,
            )
            self.assertEqual(len(events), 2)
            self.assertEqual(events[0].title, "WWDC 2027 Keynote")
            self.assertEqual(events[1].title, "Special Event Livestream")
            self.assertEqual(events[0].location, "YouTube Live")

            ics_path = os.path.join(tmpdir, "out.ics")
            generate_ics(events, ics_path)
            with open(ics_path, "rb") as f:
                cal = Calendar.from_ical(f.read())
            vevents = [c for c in cal.walk() if c.name == "VEVENT"]
            self.assertEqual(str(vevents[0].get("summary")), "[Apple] WWDC 2027 Keynote")
            self.assertEqual(
                str(vevents[0].get("location")),
                "YouTube Live - https://www.youtube.com/watch?v=vidLive1",
            )
            self.assertEqual(str(vevents[0].get("location")).count("https://"), 1)

    def test_youtube_non_live_cache_skips_repeat_fetches_and_respects_ttl(self):
        rss_xml = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">'
            b'<entry><yt:videoId>vidUpload</yt:videoId><title>Product Launch Video</title>'
            b'<link rel="alternate" href="https://www.youtube.com/watch?v=vidUpload"/></entry>'
            b'<entry><yt:videoId>vidEnded</yt:videoId><title>Keynote Livestream</title>'
            b'<link rel="alternate" href="https://www.youtube.com/watch?v=vidEnded"/></entry>'
            b'<entry><yt:videoId>vidFlaky</yt:videoId><title>DevDay Event</title>'
            b'<link rel="alternate" href="https://www.youtube.com/watch?v=vidFlaky"/></entry>'
            b'</feed>'
        )
        watch_calls = []

        def fake_get(url, timeout=15):
            if "feeds/videos.xml" in url:
                return MagicMock(status_code=200, content=rss_xml)
            watch_calls.append(url)
            if "vidUpload" in url:
                return MagicMock(status_code=200, text="<html>regular video</html>")
            if "vidEnded" in url:
                return MagicMock(
                    status_code=200,
                    text='"liveBroadcastDetails":{"isLiveNow":false,"startTimestamp":"2026-01-01T10:00:00Z","endTimestamp":"2026-01-01T12:00:00Z"}',
                )
            if "vidFlaky" in url:
                return MagicMock(status_code=503, text="Service Unavailable")
            return MagicMock(status_code=404, text="")

        mock_session = MagicMock()
        mock_session.get.side_effect = fake_get

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "sources.yaml")
            cache_path = os.path.join(tmpdir, "non_live.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                yaml.safe_dump({
                    "youtube_channels": [{"id": "UC_TEST", "name": "Test", "company": "Test"}]
                }, f)

            t0 = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
            check_youtube_streams(cfg_path, now=t0, session=mock_session, cache_path=cache_path, check_streams_tab=False)
            self.assertEqual(len(watch_calls), 3)

            with open(cache_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            self.assertIn("vidUpload", cached)
            self.assertIn("vidEnded", cached)
            self.assertNotIn("vidFlaky", cached)

            # Second run within TTL: only vidFlaky is fetched again
            watch_calls.clear()
            check_youtube_streams(
                cfg_path, now=t0 + timedelta(hours=6), session=mock_session,
                cache_path=cache_path, check_streams_tab=False,
            )
            self.assertEqual(watch_calls, ["https://www.youtube.com/watch?v=vidFlaky"])

            # Third run past 7-day TTL: all 3 are checked again
            watch_calls.clear()
            check_youtube_streams(
                cfg_path, now=t0 + timedelta(days=8), session=mock_session,
                cache_path=cache_path, check_streams_tab=False,
            )
            self.assertEqual(len(watch_calls), 3)

    def test_youtube_streams_tab_discovery_catches_scheduled_live_outside_rss(self):
        future_ts = int(datetime(2027, 11, 30, 16, 30, tzinfo=timezone.utc).timestamp())
        initial_data = {
            "contents": {
                "twoColumnBrowseResultsRenderer": {
                    "tabs": [{
                        "tabRenderer": {
                            "content": {
                                "richGridRenderer": {
                                    "contents": [
                                        {
                                            "richItemRenderer": {
                                                "content": {
                                                    "videoRenderer": {
                                                        "videoId": "schedAws1",
                                                        "title": {"runs": [{"text": "AWS re:Invent 2027 CEO Keynote"}]},
                                                        "upcomingEventData": {"startTime": str(future_ts)},
                                                    }
                                                }
                                            }
                                        },
                                        {
                                            "richItemRenderer": {
                                                "content": {
                                                    "videoRenderer": {
                                                        "videoId": "oldArchive1",
                                                        "title": {"runs": [{"text": "AWS re:Invent 2025 Keynote"}]},
                                                    }
                                                }
                                            }
                                        },
                                    ]
                                }
                            }
                        }
                    }]
                }
            }
        }
        streams_html = f"<html><script>var ytInitialData = {json.dumps(initial_data)};</script></html>"

        candidates = parse_streams_tab_candidates(streams_html)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["video_id"], "schedAws1")
        self.assertEqual(candidates[0]["start_timestamp"], future_ts)

        empty_rss = b"<feed xmlns='http://www.w3.org/2005/Atom'></feed>"
        watch_fetches = []

        def fake_get(url, timeout=15):
            if "feeds/videos.xml" in url:
                return MagicMock(status_code=200, content=empty_rss)
            if "/streams" in url:
                return MagicMock(status_code=200, text=streams_html)
            watch_fetches.append(url)
            return MagicMock(status_code=404, text="")

        mock_session = MagicMock()
        mock_session.get.side_effect = fake_get

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "sources.yaml")
            with open(cfg_path, "w", encoding="utf-8") as f:
                yaml.safe_dump({
                    "youtube_channels": [{
                        "id": "UC_AWS",
                        "name": "Amazon Web Services",
                        "company": "AWS",
                        "category": "Data & Cloud Infrastructure",
                        "default_duration_minutes": 120,
                    }]
                }, f)

            events = check_youtube_streams(
                cfg_path,
                now=datetime(2027, 11, 1, tzinfo=timezone.utc),
                session=mock_session,
                cache_path=None,
                check_streams_tab=True,
            )
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].uid, "yt-schedAws1")
            self.assertEqual(events[0].title, "AWS re:Invent 2027 CEO Keynote")
            self.assertEqual(events[0].start_time, datetime(2027, 11, 30, 16, 30, tzinfo=timezone.utc))
            self.assertEqual(watch_fetches, [])

    def test_manage_add_channel_and_add_event(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sources_path = os.path.join(tmpdir, "sources.yaml")
            curated_path = os.path.join(tmpdir, "curated.yaml")
            with open(sources_path, "w", encoding="utf-8") as f:
                yaml.safe_dump({"techmeme": {"positive_keywords": []}, "youtube_channels": []}, f)
            with open(curated_path, "w", encoding="utf-8") as f:
                yaml.safe_dump({"events": []}, f)

            ch_args = SimpleNamespace(
                channel_id="UC1234567890123456789012",
                handle=None,
                company="Figma",
                name="Figma",
                category="Software & Dev Tools",
                duration=90,
            )
            cmd_add_channel(ch_args, sources_path=sources_path)
            cmd_add_channel(ch_args, sources_path=sources_path)  # duplicate ignored

            with open(sources_path, "r", encoding="utf-8") as f:
                sources = yaml.safe_load(f)
            self.assertEqual(len(sources["youtube_channels"]), 1)
            ch = sources["youtube_channels"][0]
            self.assertEqual(ch["company"], "Figma")
            self.assertNotIn("canonical_time", ch)
            self.assertNotIn("canonical_tz", ch)
            self.assertNotIn("livestream_hub", ch)
            self.assertEqual(sources["techmeme"]["positive_keywords"], ["Figma Event", "Figma Keynote"])

            ev_args = SimpleNamespace(
                uid="figma-config-2027",
                title="Figma Config 2027 Keynote",
                company="Figma",
                category="Software & Dev Tools",
                start_time="2027-06-23T09:00:00-07:00",
                end_time="2027-06-23T11:00:00-07:00",
                stream_url="https://www.youtube.com/@Figma/streams",
                source_url="https://config.figma.com/",
                description="Opening keynote.",
                location="Livestream",
            )
            cmd_add_event(ev_args, curated_path=curated_path)
            cmd_add_event(ev_args, curated_path=curated_path)  # duplicate ignored

            with open(curated_path, "r", encoding="utf-8") as f:
                curated = yaml.safe_load(f)
            self.assertEqual(len(curated["events"]), 1)
            self.assertEqual(curated["events"][0]["uid"], "figma-config-2027")

            bad_ev_args = SimpleNamespace(**{**ev_args.__dict__, "uid": "bad-tz", "start_time": "2027-06-23T09:00:00"})
            with self.assertRaises(SystemExit):
                cmd_add_event(bad_ev_args, curated_path=curated_path)


if __name__ == "__main__":
    unittest.main()
