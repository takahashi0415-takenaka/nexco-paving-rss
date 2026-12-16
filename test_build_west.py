import datetime as dt
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape

import build_west


NOW = dt.datetime(2026, 12, 16, 3, 0, tzinfo=dt.timezone.utc)


def make_item(title, desc, link="https://example.com/item/1"):
    xml = (
        "<item><title>" + escape(title) + "</title>"
        "<description>" + escape(desc) + "</description>"
        "<link>" + escape(link) + "</link></item>"
    )
    import xml.etree.ElementTree as ET
    return ET.fromstring(xml)


class WestBuildTests(unittest.TestCase):
    def test_todays_paving_feed_item_is_added(self):
        item = make_item("舗装工事", "公告日: 2026/12/16")
        with patch("build_west.fetch_page_text", return_value=""):
            state = build_west.run([(item, "関西", "一般競争")], {}, NOW)
        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["events"][0]["発注支社"], "関西")

    def test_old_announcement_is_not_added(self):
        item = make_item("舗装工事", "公告日: 2026/12/15")
        with patch("build_west.fetch_page_text", return_value=""):
            state = build_west.run([(item, "本社", "一般競争")], {}, NOW)
        self.assertEqual(len(state["events"]), 0)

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
