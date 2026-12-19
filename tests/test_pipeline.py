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
from src.extractors.youtube import parse_live_details
from src.pipeline import PipelineResult, merge_and_deduplicate
from src.generator import generate_ics, generate_html, generate_health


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

    def test_html_escapes_script_and_includes_all_categories(self):
        ev = KeynoteEvent(
            uid="xss-1",
            title="Bad </script><img src=x onerror=alert(1)>",
            company="TestCo",
            category="AI & LLMs",
            start_time=datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc),
            end_time=datetime(2027, 1, 1, 11, 0, tzinfo=timezone.utc),
            stream_url="javascript:alert(1)",
            description="Desc",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            html_path = os.path.join(tmpdir, "index.html")
            generate_html([ev], html_path)
            with open(html_path, "r", encoding="utf-8") as f:
                html = f.read()

        self.assertNotIn("Bad </script>", html)
        self.assertIn("Bad <\\/script>", html)
        for cat in VALID_CATEGORIES:
            self.assertIn(f"filterEvents('{cat}'", html)

    def test_health_json_generation(self):
        res = PipelineResult(
            events=[],
            uncovered_leads=[{"title": "Lead 1", "start_date": date(2027, 1, 5), "end_date": date(2027, 1, 6), "url": "https://x"}],
            errors=["youtube:Apple: HTTP 503"],
            ran_at=datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            health_path = os.path.join(tmpdir, "health.json")
            generate_health(res, health_path)
            with open(health_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        self.assertEqual(data["status"], "degraded")
        self.assertEqual(data["errors_count"], 1)
        self.assertEqual(data["leads_count"], 1)


if __name__ == "__main__":
    unittest.main()
