import datetime as dt
from io import BytesIO
import subprocess
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch
from xml.sax.saxutils import escape

import build_west


NOW = dt.datetime(2026, 12, 16, 3, 0, tzinfo=dt.timezone.utc)


def make_item(title, desc, link="https://example.com/item/1", pubdate=""):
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
    import xml.etree.ElementTree as ET
    return ET.fromstring(xml)


class WestBuildTests(unittest.TestCase):
    def test_fetch_url_retries_with_a_bounded_timeout(self):
        response = subprocess.CompletedProcess(
            args=["curl"],
            returncode=0,
            stdout=b"<rss />",
            stderr=b"",
        )
        with patch("build_west.time.sleep") as sleep, patch(
            "build_west.subprocess.run",
            side_effect=[
                subprocess.TimeoutExpired(cmd="curl", timeout=3),
                response,
            ],
        ) as run:
            result = build_west.fetch_url(
                "https://example.com/feed.xml",
                timeout=1,
            )

        self.assertEqual(result, b"<rss />")
        self.assertEqual(run.call_args.kwargs["timeout"], 3)
        retry_command = run.call_args_list[1].args[0]
        self.assertIn("--tlsv1.2", retry_command)
        self.assertIn("--tls-max", retry_command)
        self.assertIn("--retry-all-errors", retry_command)
        sleep.assert_called_once_with(1)

    def test_fetch_url_reports_curl_stderr_after_all_retries(self):
        error = subprocess.CalledProcessError(
            returncode=35,
            cmd=["curl"],
            stderr=b"TLS handshake failed",
        )
        with patch("build_west.time.sleep"), patch(
            "build_west.subprocess.run",
            side_effect=[error, error, error],
        ), patch(
            "build_west.urllib.request.urlopen",
            side_effect=build_west.urllib.error.URLError("fallback failure"),
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "curl exit 35: TLS handshake failed",
            ):
                build_west.fetch_url("https://example.com/feed.xml")

    def test_fetch_url_falls_back_to_urllib_when_curl_fails(self):
        error = subprocess.CalledProcessError(
            returncode=35,
            cmd=["curl"],
            stderr=b"TLS handshake failed",
        )
        with patch("build_west.time.sleep"), patch(
            "build_west.subprocess.run",
            side_effect=[error, error, error],
        ), patch(
            "build_west.urllib.request.urlopen",
            return_value=BytesIO(b"<rss />"),
        ) as urlopen:
            result = build_west.fetch_url("https://example.com/feed.xml")

        self.assertEqual(result, b"<rss />")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 15)

    def test_partial_feed_failure_keeps_successful_feed_items(self):
        feeds = {
            "一般競争": {
                "本社": "https://example.com/failing.xml",
                "関西": "https://example.com/working.xml",
            }
        }
        working_rss = b"<rss><channel><item><title>test</title></item></channel></rss>"

        def fetch(url):
            if url.endswith("failing.xml"):
                raise RuntimeError("connection reset")
            return working_rss

        with patch.object(build_west, "SOURCE_FEEDS", feeds), patch(
            "build_west.fetch_url",
            side_effect=fetch,
        ):
            items = build_west.read_feed_items()

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0][1], "関西")

    def test_epi_feed_prefers_http_when_adding_fallbacks(self):
        feeds = {
            "一般競争": {
                "本社": "https://www.epi-asp.fwd.ne.jp/rss/test.xml",
            }
        }
        rss = b"<rss><channel><item><title>test</title></item></channel></rss>"

        with patch.object(build_west, "SOURCE_FEEDS", feeds), patch(
            "build_west.fetch_url",
            return_value=rss,
        ) as fetch:
            items = build_west.read_feed_items()

        self.assertEqual(len(items), 1)
        self.assertEqual(
            fetch.call_args.args[0],
            "http://www.epi-asp.fwd.ne.jp/rss/test.xml",
        )

    def test_all_feed_failures_are_reported_as_an_error(self):
        feeds = {
            "一般競争": {
                "本社": "https://example.com/failing.xml",
            }
        }

        with patch.object(build_west, "SOURCE_FEEDS", feeds), patch(
            "build_west.fetch_url",
            side_effect=RuntimeError("connection reset"),
        ):
            with self.assertRaisesRegex(RuntimeError, "全て取得できません"):
                build_west.read_feed_items()

    def test_todays_paving_feed_item_is_added(self):
        item = make_item("舗装工事", "公告日: 2026/12/16")
        with patch("build_west.fetch_page_text", return_value=""):
            state = build_west.run([(item, "関西", "一般競争")], {}, NOW)
        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["events"][0]["発注支社"], "関西")

    def test_old_announcement_is_not_added(self):
        item = make_item("舗装工事", "公告日: 2026/12/14")
        with patch("build_west.fetch_page_text", return_value=""):
            state = build_west.run([(item, "本社", "一般競争")], {}, NOW)
        self.assertEqual(len(state["events"]), 0)

    def test_yesterday_publication_date_is_added(self):
        item = make_item(
            "舗装工事",
            "",
            pubdate="Tue, 15 Dec 2026 09:00:00 +0900",
        )
        with patch("build_west.fetch_page_text", return_value=""):
            state = build_west.run([(item, "関西", "一般競争")], {}, NOW)

        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(
            state["events"][0]["日付情報"]["公告日"],
            "2026/12/15",
        )

    def test_update_notice_is_excluded(self):
        item = make_item("【訂正】舗装工事", "公告日: 2026/12/16")
        with patch("build_west.fetch_page_text", return_value=""):
            state = build_west.run([(item, "本社", "一般競争")], {}, NOW)
        self.assertEqual(len(state["events"]), 0)

    def test_missing_announcement_date_is_not_added(self):
        item = make_item("舗装工事", "開札日: 2026/12/20")
        with patch("build_west.fetch_page_text", return_value=""):
            state = build_west.run([(item, "本社", "一般競争")], {}, NOW)
        self.assertEqual(len(state["events"]), 0)

    def test_feed_publication_date_is_used_when_announcement_is_missing(self):
        item = make_item(
            "舗装工事",
            "",
            pubdate="Wed, 16 Dec 2026 09:00:00 +0900",
        )
        with patch("build_west.fetch_page_text", return_value=""):
            state = build_west.run([(item, "関西", "一般競争")], {}, NOW)

        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(
            state["events"][0]["日付情報"]["公告日"],
            "2026/12/16",
        )

    def test_reiwa_date_is_normalized(self):
        self.assertEqual(
            build_west.normalize_date("令和8年12月16日"),
            "2026/12/16"
        )

    def test_multiple_prefectures_are_extracted(self):
        self.assertEqual(
            build_west.extract_location("大阪府と兵庫県で施工"),
            "大阪府・兵庫県"
        )

    def test_duplicate_is_not_added_twice(self):
        item = make_item("舗装工事", "公告日: 2026/12/16")
        with patch("build_west.fetch_page_text", return_value=""):
            state = build_west.run([(item, "関西", "一般競争")], {}, NOW)
            state = build_west.run([(item, "関西", "一般競争")], state, NOW)
        self.assertEqual(len(state["events"]), 1)

    def test_ten_official_feeds_are_configured(self):
        count = sum(len(branches) for branches in build_west.SOURCE_FEEDS.values())
        self.assertEqual(count, 10)


if __name__ == "__main__":
    unittest.main()
