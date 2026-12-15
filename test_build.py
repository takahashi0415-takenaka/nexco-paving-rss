import datetime as dt
import email.utils
import unittest
from xml.sax.saxutils import escape
import build

NOW=dt.datetime(2026,12,15,tzinfo=dt.timezone.utc)
def feed(rows):
    parts=[]
    for title,desc,link,day in rows:
        parts.append('<item><title>'+escape(title)+'</title><description>'+escape(desc)+'</description><link>'+escape(link)+'</link><pubDate>'+email.utils.format_datetime(day)+'</pubDate></item>')
    return ('<rss><channel>'+''.join(parts)+'</channel></rss>').encode()

class MonitorTest(unittest.TestCase):
    def test_new_change_history_and_dedup(self):
        a=('中央自動車道 舗装補修工事（2026年度）','工種:舗装工事 参加受付期限:2026/12/20 16:00 開札日時:2027/01/21','https://example.com/bid?id=1',NOW)
        b=('中央自動車道 舗装補修工事（2026年度）【2026.12.15 訂正】','工種:舗装工事 参加受付期限:2026/12/22 16:00 開札日時:2027/01/25','https://example.com/bid?id=2',NOW)
        s=build.run(feed([a,b]),{},NOW)
        self.assertEqual(len(s['cases']),1)
        self.assertEqual([x['種別'] for x in s['events']],['新規','変更'])
        self.assertEqual(s['events'][1]['変更内容']['開札日']['変更後'],'2027/01/25')
        build.run(feed([a,b]),s,NOW)
        self.assertEqual(len(s['events']),2)
    def test_question_ignored(self):
        row=('中央道 舗装工事【質問回答】','開札日時:2027/01/01','https://example.com/a',NOW)
        self.assertEqual(len(build.run(feed([row]),{},NOW)['events']),0)
    def test_unknown_change_not_new(self):
        row=('中央道 舗装工事【訂正】','開札日時:2027/01/01','https://example.com/a',NOW)
        self.assertEqual(len(build.run(feed([row]),{},NOW)['events']),0)
    def test_missing_date_is_not_invented(self):
        row=('中央道 舗装工事','工種:舗装工事','https://example.com/a',NOW)
        s=build.run(feed([row]),{},NOW)
        self.assertEqual(next(iter(s['cases'].values()))['公告日'],'')
    def test_cancel(self):
        a=('中央道 舗装工事','開札日時:2027/01/01','https://example.com/a',NOW)
        b=('中央道 舗装工事【取消】','開札日時:2027/01/01','https://example.com/b',NOW)
        s=build.run(feed([a,b]),{},NOW)
        self.assertEqual(s['events'][-1]['種別'],'取消')

if __name__=='__main__': unittest.main()
