
"""NEXCO paving RSS monitor. Python 3.12, standard library only."""

import datetime as dt
import email.utils
import hashlib
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET

from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse, parse_qs

SOURCE = 'https://contract.c-nexco.co.jp/notice/rss/construction_02.xml'
STATE = Path(os.getenv('RSS_STATE', 'state.json'))
OUT = Path(os.getenv('RSS_OUT', 'docs'))

JST = dt.timezone(dt.timedelta(hours=9))
UTC = dt.timezone.utc

PREFECTURES = [
    '北海道',
    '青森県', '岩手県', '宮城県', '秋田県', '山形県', '福島県',
    '茨城県', '栃木県', '群馬県', '埼玉県', '千葉県', '東京都',
    '神奈川県', '新潟県', '富山県', '石川県', '福井県',
    '山梨県', '長野県', '岐阜県', '静岡県', '愛知県',
    '三重県', '滋賀県', '京都府', '大阪府', '兵庫県',
    '奈良県', '和歌山県', '鳥取県', '島根県', '岡山県',
    '広島県', '山口県', '徳島県', '香川県', '愛媛県',
    '高知県', '福岡県', '佐賀県', '長崎県', '熊本県',
    '大分県', '宮崎県', '鹿児島県', '沖縄県'
]

PREF_RE = re.compile('|'.join(
    re.escape(p) for p in PREFECTURES
))

DATE = (
    r'((?:20\d{2}[/.-]\d{1,2}[/.-]\d{1,2})'
    r'|(?:令和\d{1,2}年\d{1,2}月\d{1,2}日))'
)

UPDATE_WORDS = re.compile(
    r'訂正|変更|取消|中止|延期|更新|差替|差し替え|'
    r'情報更新|内容修正|一部修正'
)

SKIP_WORDS = re.compile(
    r'質問|回答|落札|契約|結果|見積|交付図書|正誤表'
)

DATE_FIELDS = ('公告日', '開札日', '参加受付期限')


def text(node, tag):
    child = node.find(tag)
    return ''.join(child.itertext()).strip() if child is not None else ''


def normalize(s):
    return re.sub(
        r'[\s\u3000]+',
        '',
        s
    ).translate(
        str.maketrans('（）', '()')
    ).casefold()


def normalize_date(value):
    if not value:
        return ''

    value = value.strip()

    m = re.search(
        r'令和(\d{1,2})年(\d{1,2})月(\d{1,2})日',
        value
    )

    if m:
        year = 2018 + int(m.group(1))
        month = int(m.group(2))
        day = int(m.group(3))
        return f'{year:04d}/{month:02d}/{day:02d}'

    m = re.search(
        r'(20\d{2})[/.-](\d{1,2})[/.-](\d{1,2})',
        value
    )

    if m:
        year, month, day = map(int, m.groups())
        return f'{year:04d}/{month:02d}/{day:02d}'

    return ''


def extract_date(label, source):
    m = re.search(
        r'(?:' + label + r')\s*[：:]?\s*' + DATE,
        source
    )
    return normalize_date(m.group(1)) if m else ''


def parse_date(item):
    try:
        value = email.utils.parsedate_to_datetime(
            text(item, 'pubDate')
        )

        if value.tzinfo is None:
            value = value.replace(tzinfo=JST)

        return value.astimezone(UTC)

    except (ValueError, TypeError, AttributeError):
        return None


def official_id(item):
    for raw in (text(item, 'link'), text(item, 'guid')):
        params = parse_qs(urlparse(raw).query)

        for name in (
            'ankenNo', 'anken_no', 'koujiNo',
            'kouji_no', 'bidNo', 'bid_no'
        ):
            if params.get(name):
                return name + ':' + params[name][0]

    return ''


class TextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def fetch_page_text(url):
    if not url:
        return ''

    try:
        req = urllib.request.Request(
            url,
            headers={'User-Agent': 'Mozilla/5.0'}
        )

        with urllib.request.urlopen(req, timeout=20) as response:
            html = response.read().decode(
                'utf-8',
                errors='replace'
            )

        parser = TextParser()
        parser.feed(html)

        return re.sub(
            r'\s+',
            ' ',
            ' '.join(parser.parts)
        )

    except Exception as e:
        print(f'詳細ページ取得失敗: {url} / {e}')
        return ''


def extract_location(source):
    """
    施工場所・工事場所などの記載部分から
    都道府県名だけを抽出する。
    """

    labels = (
        r'施工場所|工事場所|施工箇所|工事箇所|'
        r'施工地域|工事区域'
    )

    m = re.search(
        r'(?:' + labels + r')\s*[：:]?\s*(.{1,600})',
        source
    )

    if m:
        location_text = m.group(1)

        # 次の項目に移った場合はそこで区切る
        location_text = re.split(
            r'(?:工事概要|工事内容|工期|入札方式|'
            r'発注機関|担当部署|契約方式|入札公告日|'
            r'公告日|開札日時|開札日|参加受付期限)',
            location_text
        )[0]
    else:
        # 自）～至）形式にも対応
        m = re.search(
            r'自\s*[）)]?\s*([^。]{1,300}?)'
            r'至\s*[）)]?\s*([^。]{1,300})',
            source
        )

        if not m:
            return ''

        location_text = m.group(0)

    found = []

    for prefecture in PREF_RE.findall(location_text):
        if prefecture not in found:
            found.append(prefecture)

    return '・'.join(found)


def get_fields(item):
    title = text(item, 'title')
    desc = text(item, 'description')
    url = text(item, 'link')

    page_text = fetch_page_text(url)

    combined = desc + ' ' + page_text

    notice_date = extract_date(
        '公告日|入札公告日|公告年月日',
        title + ' ' + combined
    )

    location = extract_location(combined)

    opening_date = extract_date(
        '開札日時|開札日',
        desc + ' ' + page_text
    )

    application_deadline = extract_date(
        '参加受付期限|参加申請(?:書)?(?:受付)?期限|'
        '申請期限|受付期限',
        desc + ' ' + page_text
    )

    return {
        '案件名': re.sub(r'【[^】]*】', '', title).strip(),
        '公告日': notice_date,
        '施工場所': location,
        '開札日': opening_date,
        '参加受付期限': application_deadline,
        'URL': url,
        '概要': desc
    }


def is_paving(title, desc):
    source = title + ' ' + desc

    # 舗装関連の工事を対象とする
    if '舗装' in source:
        return True

    # 舗装という文字がなくても明確に路面補修等と分かるもの
    if re.search(r'路面補修|路面修繕|アスファルト舗装', source):
        return True

    return False


def is_update(title, desc):
    source = title + ' ' + desc

    if UPDATE_WORDS.search(source):
        return True

    if SKIP_WORDS.search(source):
        return True

    return False


def make_key(item, title):
    ident = official_id(item)

    if ident:
        return 'id:' + ident

    norm = normalize(title)

    return 'name:' + hashlib.sha256(
        norm.encode()
    ).hexdigest()[:24]


def run(xml_bytes, state, now=None):
    if now is None:
        now = dt.datetime.now(UTC)

    today = now.astimezone(JST).date()

    root = ET.fromstring(xml_bytes)
    items = root.findall('./channel/item')

    if not items:
        raise ValueError(
            'RSSにitemがありません。更新せず終了します。'
        )

    state.setdefault('cases', {})
    state.setdefault('events', [])
    state.setdefault('seen_items', [])

    seen = set(state['seen_items'])

    for item in sorted(
        items,
        key=lambda x: parse_date(x) or
        dt.datetime.min.replace(tzinfo=UTC)
    ):
        title = text(item, 'title')
        desc = text(item, 'description')
        url = text(item, 'link')

        # 舗装工事以外は除外
        if not is_paving(title, desc):
            continue

        # 情報更新・訂正などは除外
        if is_update(title, desc):
            continue

        fingerprint = hashlib.sha256(
            (
                text(item, 'guid') + '|'
                + url + '|'
                + title + '|'
                + desc
            ).encode()
        ).hexdigest()

        if fingerprint in seen:
            continue

        fields = get_fields(item)

        # 公告日が取得できない案件は対象外
        if not fields['公告日']:
            print(f"公告日不明のため除外: {title}")
            continue

        # 公告日が今日の案件だけを対象にする
        if fields['公告日'] != today.strftime('%Y/%m/%d'):
            continue

        key = make_key(item, title)

        # すでに登録済みの案件は再配信しない
        if key in state['cases']:
            seen.add(fingerprint)
            continue

        state['cases'][key] = {
            **fields,
            '状態': '有効'
        }

        date_info = {
            field: fields.get(field, '')
            for field in DATE_FIELDS
        }

        state['events'].append({
            '案件ID': key,
            '種別': '新着',
            '検出日時': now.isoformat(),
            '配信日時': now.isoformat(),
            '変更内容': {},
            '案件名': fields['案件名'],
            'URL': fields['URL'],
            '施工場所': fields['施工場所'],
            '日付情報': date_info
        })

        seen.add(fingerprint)

        print(f"新着案件を追加: {fields['案件名']}")

    state['seen_items'] = sorted(seen)

    return state


def write(state, now=None):
    if now is None:
        now = dt.datetime.now(UTC)

    OUT.mkdir(
        parents=True,
        exist_ok=True
    )

    STATE.write_text(
        json.dumps(
            state,
            ensure_ascii=False,
            indent=2
        ),
        encoding='utf-8'
    )

    for filename, key in (
        ('cases.json', 'cases'),
        ('history.json', 'events')
    ):
        (OUT / filename).write_text(
            json.dumps(
                state[key],
                ensure_ascii=False,
                indent=2
            ),
            encoding='utf-8'
        )

    rss = ET.Element('rss', version='2.0')
    channel = ET.SubElement(rss, 'channel')

    channel_fields = [
        ('title', 'NEXCO中日本 舗装工事 新着入札案件'),
        ('link', SOURCE),
        ('description', '公告日が本日の舗装関連工事の新着入札案件'),
        ('language', 'ja'),
        ('lastBuildDate', email.utils.format_datetime(now))
    ]

    for key, value in channel_fields:
        ET.SubElement(channel, key).text = value

    today = now.astimezone(JST).date()

    for index, event in enumerate(state['events']):
        date_info = event.get('日付情報', {})

        # 今日公告された案件だけを掲載
        if date_info.get('公告日') != today.strftime('%Y/%m/%d'):
            continue

        item = ET.SubElement(channel, 'item')

        ET.SubElement(item, 'title').text = event['案件名']

        ET.SubElement(item, 'link').text = (
            event.get('URL') or SOURCE
        )

        ET.SubElement(
            item,
            'guid',
            isPermaLink='false'
        ).text = f"{event['案件ID']}-{index}"

        detected = dt.datetime.fromisoformat(
            event['検出日時']
        )

        ET.SubElement(item, 'pubDate').text = (
            email.utils.format_datetime(detected)
        )

        descriptions = []

        for field in DATE_FIELDS:
            value = date_info.get(field, '')
            if value:
                descriptions.append(f'{field}: {value}')

        location = event.get('施工場所', '')
        if location:
            descriptions.append(f'施工場所: {location}')

        ET.SubElement(item, 'description').text = (
            ' / '.join(descriptions)
        )

    ET.indent(rss, space='  ')

    ET.ElementTree(rss).write(
        OUT / 'rss.xml',
        encoding='utf-8',
        xml_declaration=True
    )


def main():
    state = (
        json.loads(
            STATE.read_text(encoding='utf-8')
        )
        if STATE.exists()
        else {}
    )

    req = urllib.request.Request(
        SOURCE,
        headers={
            'User-Agent': 'NEXCO-Paving-RSS-Monitor/1.0'
        }
    )

    with urllib.request.urlopen(
        req,
        timeout=30
    ) as response:
        xml = response.read()

    now = dt.datetime.now(UTC)

    write(
        run(xml, state, now),
        now
    )

    print(
        f"Cases: {len(state['cases'])}; "
        f"events: {len(state['events'])}"
    )


if __name__ == '__main__':
    main()
