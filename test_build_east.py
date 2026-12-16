import datetime as dt
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch
from xml.sax.saxutils import escape

import build_east


NOW = dt.datetime(2026, 12, 16, 3, 0, tzinfo=dt.timezone.utc)


def make_item(title, desc, link="https://example.com/item/1"):
    xml = (
        "<item><title>" + escape(title) + "</title>"
        "<description>" + escape(desc) + "</description>"
        "<link>" + escape(link) + "</link></item>"
    )
    return ET.fromstring(xml)


class EastBuildTests(unittest.TestCase):
    def test_todays_paving_announcement_is_added(self):
        item = make_item("舗装補修工事", "公告日: 2026/12/16")
        fields = {
            "案件名": "舗装補修工事",
            "公告日": "2026/12/16",
            "開札日": "",
            "参加受付期限": "",
            "施工場所": "",
            "発注支社": "関東",
            "URL": "https://example.com/item/1",
        }
        with patch("build_east.build_west.get_fields", return_value=fields):
            state = build_east.run([(item, "関東")], {}, NOW)

        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["events"][0]["発注支社"], "関東")

    def test_non_paving_and_update_notices_are_excluded(self):
        civil = make_item("橋梁補修工事", "公告日: 2026/12/16")
        update = make_item("舗装工事【訂正】", "公告日: 2026/12/16")
        with patch("build_east.build_west.get_fields") as get_fields:
            state = build_east.run(
                [(civil, "本社"), (update, "本社")],
                {},
                NOW,
            )

        self.assertEqual(len(state["events"]), 0)
        get_fields.assert_not_called()

    def test_old_announcement_is_excluded(self):
        item = make_item("舗装工事", "公告日: 2026/12/15")
        fields = {
            "案件名": "舗装工事",
            "公告日": "2026/12/15",
            "開札日": "",
            "参加受付期限": "",
            "施工場所": "",
            "発注支社": "本社",
            "URL": "https://example.com/item/1",
        }
        with patch("build_east.build_west.get_fields", return_value=fields):
            state = build_east.run([(item, "本社")], {}, NOW)

        self.assertEqual(len(state["events"]), 0)

    def test_duplicate_is_not_added_twice(self):
        item = make_item("舗装工事", "公告日: 2026/12/16")
        fields = {
            "案件名": "舗装工事",
            "公告日": "2026/12/16",
            "開札日": "",
            "参加受付期限": "",
            "施工場所": "",
            "発注支社": "本社",
            "URL": "https://example.com/item/1",
        }
        with patch("build_east.build_west.get_fields", return_value=fields):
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
            "build_east.build_west.fetch_url",
            side_effect=[RuntimeError("unavailable"), working],
        ):
            items = build_east.read_feed_items()

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0][1], "関東")


if __name__ == "__main__":
    unittest.main()
