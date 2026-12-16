
"""NEXCO 中日本 舗装工事 RSS monitor."""

import datetime as dt
import email.utils
import hashlib
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from html import unescape
from xml.sax.saxutils import escape


SOURCE = "https://contract.c-nexco.co.jp/notice/rss/construction_02.xml"
JST = dt.timezone(dt.timedelta(hours=9))

PREFECTURES = [
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県",
    "茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都",
    "神奈川県", "新潟県", "富山県", "石川県", "福井県", "山梨県",
    "長野県", "岐阜県", "静岡県", "愛知県", "三重県",
    "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県",
    "鳥取県", "島根県", "岡山県", "広島県", "山口県",
    "徳島県", "香川県", "愛媛県", "高知県",
    "福岡県", "佐賀県", "長崎県", "熊本県", "大分県",
    "宮崎県", "鹿児島県", "沖縄県",
]

PREF_RE = re.compile("|".join(map(re.escape, PREFECTURES)))

UPDATE_WORDS = [
    "訂正", "変更", "修正", "取消", "取り消し",
    "中止", "延期", "質問回答", "質問及び回答",
    "回答書", "差替", "差し替え", "再公告",
]

SKIP_WORDS = [
    "質問回答", "質問及び回答", "回答書",
    "訂正", "変更", "修正", "取消", "取り消し",
    "中止", "延期", "差替", "差し替え", "再公告",
]


def clean(value):
    value = unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    value = value.replace("\xa0", " ")
    return re.sub(r"\s+", " ", value).strip()


def fetch_url(url):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def fetch_page_text(url):
    if not url:
        return ""
    try:
        raw = fetch_url(url)
        text = raw.decode("utf-8", errors="replace")
        return clean(text)
    except Exception:
        return ""


def normalize_date(value):
    if not value:
        return ""

    value = str(value).strip()

    patterns = [
        r"(20\d{2})[年/\-.]\s*(\d{1,2})[月/\-.]\s*(\d{1,2})日?",
    ]

    for pattern in patterns:
        match = re.search(pattern, value)
        if match:
            year, month, day = map(int, match.groups())
            try:
                return dt.date(year, month, day).strftime("%Y/%m/%d")
            except ValueError:
                return ""

    return ""


def extract_date(source, labels):
    for label in labels:
        pattern = (
            re.escape(label)
            + r"\s*[:：]?\s*"
            + r"(20\d{2}[年/\-.]\s*\d{1,2}[月/\-.]\s*\d{1,2}日?)"
        )
        match = re.search(pattern, source)
        if match:
            result = normalize_date(match.group(1))
            if result:
                return result
    return ""


def extract_location(source):
    """施工場所から都道府県名を重複なく抽出する。"""
    found = []

    for match in PREF_RE.finditer(source or ""):
        prefecture = match.group(0)
        if prefecture not in found:
            found.append(prefecture)

    return "・".join(found)


def is_paving(title, desc):
    source = (title + " " + desc).replace(" ", "")
    return (
        "舗装" in source
        or "路面補修" in source
        or "舗装補修" in source
    )


def is_update(title, desc):
    title_text = title or ""

    # 件名に訂正・変更等があるものは除外
    if any(word in title_text for word in UPDATE_WORDS):
        return True

    # 件名が通常の工事名でも、説明が更新情報なら除外
    if any(word in (desc or "") for word in SKIP_WORDS):
        return True

    return False


def get_fields(item):
    title = clean(item.findtext("title", ""))
    desc = clean(item.findtext("description", ""))
    link = clean(item.findtext("link", ""))

    page = fetch_page_text(link)
    source = desc + " " + page

    announcement = extract_date(
        source, ["公告日", "公告年月日", "公示日"]
    )
    opening = extract_date(
        source, ["開札日", "開札日時", "入札日"]
    )
    deadline = extract_date(
        source, ["参加受付期限", "参加申請期限", "申請期限"]
    )
    location = extract_location(source)

    return {
        "案件名": title,
        "公告日": announcement,
        "開札日": opening,
        "参加受付期限": deadline,
        "施工場所": location,
        "URL": link,
        "概要": desc,
    }


def make_key(item, title):
    link = clean(item.findtext("link", ""))
    base = link if link else title
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def run(xml_bytes, state, now=None):
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)

    today = now.astimezone(JST).date().strftime("%Y/%m/%d")

    state = state or {}
    cases = state.setdefault("cases", {})
    events = state.setdefault("events", [])
    seen = state.setdefault("seen_items", [])

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return state

    for item in root.findall(".//item"):
        title = clean(item.findtext("title", ""))
        desc = clean(item.findtext("description", ""))

        if not is_paving(title, desc):
            continue

        if is_update(title, desc):
            continue

        key = make_key(item, title)

        if key in seen:
            continue

        fields = get_fields(item)

        # 公告日が本日でない案件は掲載しない
        if fields["公告日"] != today:
            continue

        cases[key] = fields

        events.append({
            "種別": "新規",
            "案件名": fields["案件名"],
            "日付情報": {
                "公告日": fields["公告日"],
                "開札日": fields["開札日"],
                "参加受付期限": fields["参加受付期限"],
            },
            "施工場所": fields["施工場所"],
            "URL": fields["URL"],
        })

        seen.append(key)

    return state


def write(state, now=None):
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)

    today = now.astimezone(JST).date().strftime("%Y/%m/%d")

    docs = Path("docs")
    docs.mkdir(exist_ok=True)

    # 本日公告の案件だけRSSに掲載
    items = []

    for event in state.get("events", []):
        dates = event.get("日付情報", {})
        if dates.get("公告日") != today:
            continue

        title = escape(event.get("案件名", ""))
        url = escape(event.get("URL", ""))
        location = escape(event.get("施工場所", ""))

        description = (
            "公告日: " + escape(dates.get("公告日", ""))
            + " / 開札日: " + escape(dates.get("開札日", ""))
            + " / 参加受付期限: " + escape(dates.get("参加受付期限", ""))
            + " / 施工場所: " + location
        )

        items.append(
            "<item>"
            f"<title>{title}</title>"
            f"<description>{description}</description>"
            f"<link>{url}</link>"
            f"<guid>{url}</guid>"
            "</item>"
        )

    rss = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel>'
        '<title>NEXCO中日本 舗装工事公告情報</title>'
        '<link>https://contract.c-nexco.co.jp/</link>'
        '<description>本日公告された舗装関連工事</description>'
        + "".join(items)
        + "</channel></rss>"
    )

    (docs / "rss.xml").write_text(rss, encoding="utf-8")

    Path("state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


def main():
    xml_bytes = fetch_url(SOURCE)

    state_path = Path("state.json")
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    else:
        state = {}

    state = run(xml_bytes, state)
    write(state)


if __name__ == "__main__":
    main()
