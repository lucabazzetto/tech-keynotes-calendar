import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock
import yaml
from icalendar import Calendar
from src.models import KeynoteEvent, VALID_CATEGORIES
from src.extractors.curated import load_curated_events
from src.extractors.techmeme import load_techmeme_leads
from src.extractors.youtube import check_youtube_streams, parse_live_details
from src.pipeline import PipelineResult, find_unverified_leads, merge_and_deduplicate
from src.generator import generate_ics, generate_health
from src.main import publish_outputs


class TestKeynotePipeline(unittest.TestCase):
    def test_config_categories_match_schema(self):
        with open("config/sources.yaml", "r", encoding="utf-8") as f:
            sources = yaml.safe_load(f)
        for ch in sources.get("youtube_channels", []):
            self.assertIn(ch["category"], VALID_CATEGORIES, f"Invalid category in sources.yaml: {ch['name']}")
            self.assertIsInstance(ch["canonical_time"], str, f"canonical_time must be string: {ch['name']}")

        with open("config/curated_events.yaml", "r", encoding="utf-8") as f:
            curated = yaml.safe_load(f)
        for ev in curated.get("events", []):
            self.assertIn(ev["category"], VALID_CATEGORIES, f"Invalid category in curated_events.yaml: {ev['uid']}")

    def test_curated_events_loading(self):
        events = load_curated_events("config/curated_events.yaml", now=datetime(2026, 1, 1, tzinfo=timezone.utc))
        self.assertGreater(len(events), 0)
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
            check_youtube_streams(cfg_path, errors=errors, warnings=warnings, session=mock_session)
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
            check_youtube_streams(cfg_path, errors=errors, warnings=warnings, session=mock_session)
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


if __name__ == "__main__":
    unittest.main()
