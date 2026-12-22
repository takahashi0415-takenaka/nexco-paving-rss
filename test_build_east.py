import datetime as dt
import subprocess
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch
from xml.sax.saxutils import escape

import build_east


NOW = dt.datetime(2026, 12, 16, 3, 0, tzinfo=dt.timezone.utc)


def make_item(
    title,
    desc,
    link="https://example.com/item/1",
    pubdate="",
):
    xml = (
        "<item><title>" + escape(title) + "</title>"
        "<description>" + escape(desc) + "</description>"
        "<link>" + escape(link) + "</link></item>"
    )
    if pubdate:
        xml = xml.replace(
            "</item>",
            "<pubDate>" + escape(pubdate) + "</pubDate></item>",
        )
    return ET.fromstring(xml)


class EastBuildTests(unittest.TestCase):
    def test_fetch_url_retries_with_a_bounded_timeout(self):
        response = subprocess.CompletedProcess(
            args=["curl"],
            returncode=0,
            stdout=b"<rss />",
            stderr=b"",
        )
        with patch(
            "build_east.subprocess.run",
            side_effect=[
                subprocess.TimeoutExpired(cmd="curl", timeout=3),
                response,
            ],
        ) as run, patch("build_east.time.sleep") as sleep:
            result = build_east.fetch_url("https://example.com/feed.xml", timeout=1)

        self.assertEqual(result, b"<rss />")
        self.assertEqual(run.call_args.kwargs["timeout"], 3)
        sleep.assert_called_once_with(1)

    def test_todays_paving_announcement_is_added(self):
        item = make_item("舗装補修工事", "公告日: 2026/12/16")
        with patch("build_east.fetch_url", return_value=b""):
            state = build_east.run([(item, "関東")], {}, NOW)

        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["events"][0]["発注支社"], "関東")

    def test_todays_feed_publication_date_is_used_for_pdf_items(self):
        item = make_item(
            "舗装補修工事",
            "",
            link="https://example.com/tender.pdf",
            pubdate="Fri, 18 Dec 2026 09:00:00 +0900",
        )
        with patch("build_east.fetch_url") as fetch:
            state = build_east.run(
                [(item, "関東")],
                {},
                dt.datetime(2026, 12, 18, 3, 0, tzinfo=dt.timezone.utc),
            )

        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["events"][0]["日付情報"]["公告日"], "2026/12/18")
        fetch.assert_not_called()

    def test_generic_pdf_title_is_detected_from_pdf_text(self):
        item = make_item(
            "〇〇自動車道 管内工事",
            "",
            link="https://example.com/tender.pdf",
            pubdate="Fri, 18 Dec 2026 09:00:00 +0900",
        )
        with patch(
            "build_east.extract_pdf_text",
            return_value="公告日: 2026/12/18 工事種別: 路面補修工事",
        ):
            state = build_east.run(
                [(item, "東北")],
                {},
                dt.datetime(2026, 12, 18, 3, 0, tzinfo=dt.timezone.utc),
            )

        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["events"][0]["発注支社"], "東北")

    def test_old_feed_publication_date_is_skipped_before_detail_fetch(self):
        item = make_item(
            "舗装工事",
            "",
            pubdate="Thu, 17 Dec 2026 09:00:00 +0900",
        )
        with patch("build_east.fetch_url") as fetch:
            state = build_east.run(
                [(item, "本社")],
                {},
                dt.datetime(2026, 12, 18, 3, 0, tzinfo=dt.timezone.utc),
            )

        self.assertEqual(len(state["events"]), 0)
        fetch.assert_not_called()

    def test_non_paving_and_update_notices_are_excluded(self):
        civil = make_item("橋梁補修工事", "公告日: 2026/12/16")
        update = make_item("舗装工事【訂正】", "公告日: 2026/12/16")
        with patch("build_east.fetch_url") as fetch:
            state = build_east.run(
                [(civil, "本社"), (update, "本社")],
                {},
                NOW,
            )

        self.assertEqual(len(state["events"]), 0)
        fetch.assert_not_called()

    def test_old_announcement_is_excluded(self):
        item = make_item("舗装工事", "公告日: 2026/12/15")
        with patch("build_east.fetch_url", return_value=b""):
            state = build_east.run([(item, "本社")], {}, NOW)

        self.assertEqual(len(state["events"]), 0)

    def test_duplicate_is_not_added_twice(self):
        item = make_item("舗装工事", "公告日: 2026/12/16")
        with patch("build_east.fetch_url", return_value=b""):
            state = build_east.run([(item, "本社")], {}, NOW)
            state = build_east.run([(item, "本社")], state, NOW)

        self.assertEqual(len(state["events"]), 1)

    def test_five_official_feeds_are_configured(self):
        self.assertEqual(
            set(build_east.SOURCE_FEEDS),
            {"本社", "北海道", "東北", "関東", "新潟"},
        )

    def test_failed_feed_does_not_stop_other_feeds(self):
        feeds = {
            "本社": "https://example.com/failing.xml",
            "関東": "https://example.com/working.xml",
        }
        working = b"<rss><channel><item><title>paving</title></item></channel></rss>"
        with patch.object(build_east, "SOURCE_FEEDS", feeds), patch(
            "build_east.fetch_url",
            side_effect=[RuntimeError("unavailable"), working],
        ):
            items = build_east.read_feed_items()

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0][1], "関東")

    def test_all_feed_failures_are_reported_as_an_error(self):
        feeds = {
            "本社": "https://example.com/failing.xml",
            "関東": "https://example.com/also-failing.xml",
        }
        with patch.object(build_east, "SOURCE_FEEDS", feeds), patch(
            "build_east.fetch_url",
            side_effect=RuntimeError("unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "全て取得できません"):
                build_east.read_feed_items()


if __name__ == "__main__":
    unittest.main()
