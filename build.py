
import datetime as dt
import email.utils
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape

import build


NOW = dt.datetime(
    2026, 12, 16, 3, 0,
    tzinfo=dt.timezone.utc
)


def feed(rows):
    parts = []

    for title, desc, link, day in rows:
        parts.append(
            '<item>'
            '<title>' + escape(title) + '</title>'
            '<description>' + escape(desc) + '</description>'
            '<link>' + escape(link) + '</link>'
            '<pubDate>' + email.utils.format_datetime(day) + '</pubDate>'
            '</item>'
        )

    return (
        '<rss><channel>' +
        ''.join(parts) +
        '</channel></rss>'
    ).encode()


class MonitorTest(unittest.TestCase):

    def test_today_paving_is_added(self):
        row = (
            '中央自動車道 舗装補修工事',
            '公告日:2026/12/16 / 開札日:2027/01/21 '
            '/ 参加受付期限:2026/12/20 '
            '/ 施工場所:神奈川県秦野市',
            'https://example.com/bid?id=1',
            NOW
        )

        with patch('build.fetch_page_text', return_value=''):
            state = build.run(feed([row]), {}, NOW)

        self.assertEqual(len(state['cases']), 1)
        self.assertEqual(len(state['events']), 1)
        self.assertEqual(
            state['events'][0]['日付情報']['公告日'],
            '2026/12/16'
        )

    def test_old_announcement_is_ignored(self):
        row = (
            '中央自動車道 舗装補修工事',
            '公告日:2026/12/15',
            'https://example.com/bid?id=2',
            NOW
        )

        with patch('build.fetch_page_text', return_value=''):
            state = build.run(feed([row]), {}, NOW)

        self.assertEqual(len(state['events']), 0)

    def test_update_is_ignored(self):
        row = (
            '中央自動車道 舗装補修工事【訂正】',
            '公告日:2026/12/16',
            'https://example.com/bid?id=3',
            NOW
        )

        with patch('build.fetch_page_text', return_value=''):
            state = build.run(feed([row]), {}, NOW)

        self.assertEqual(len(state['events']), 0)

    def test_non_paving_is_ignored(self):
        row = (
            '中央自動車道橋梁補修工事',
            '公告日:2026/12/16',
            'https://example.com/bid?id=4',
            NOW
        )

        with patch('build.fetch_page_text', return_value=''):
            state = build.run(feed([row]), {}, NOW)

        self.assertEqual(len(state['events']), 0)

    def test_missing_announcement_date_is_ignored(self):
        row = (
            '中央自動車道 舗装補修工事',
            '開札日:2027/01/21',
            'https://example.com/bid?id=5',
            NOW
        )

        with patch('build.fetch_page_text', return_value=''):
            state = build.run(feed([row]), {}, NOW)

        self.assertEqual(len(state['events']), 0)

    def test_prefecture_extraction(self):
        result = build.extract_location(
            '施工場所:自) 神奈川県秦野市菩提 '
            '至) 神奈川県足柄上郡松田町'
        )

        self.assertEqual(result, '神奈川県')

    def test_multiple_prefectures(self):
        result = build.extract_location(
            '施工場所:静岡県浜松市から愛知県豊橋市まで'
        )

        self.assertEqual(result, '静岡県・愛知県')

    def test_duplicate_is_not_added(self):
        row = (
            '中央自動車道 舗装補修工事',
            '公告日:2026/12/16',
            'https://example.com/bid?id=6',
            NOW
        )

        with patch('build.fetch_page_text', return_value=''):
            state = build.run(feed([row]), {}, NOW)
            state = build.run(feed([row]), state, NOW)

        self.assertEqual(len(state['events']), 1)


if __name__ == '__main__':
    unittest.main()
