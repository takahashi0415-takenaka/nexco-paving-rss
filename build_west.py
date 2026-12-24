"""NEXCO西日本 舗装工事 RSS monitor."""

import datetime as dt
import email.utils
import hashlib
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from html import unescape
from pathlib import Path
from xml.sax.saxutils import escape


JST = dt.timezone(dt.timedelta(hours=9))

# NEXCO西日本公式RSS一覧の「舗装工事」各支社フィード
# 一般競争入札（1002011）と条件付一般競争入札（1002012）
# 公式ページ:
# https://corp.w-nexco.co.jp/procurement/library/rsslist/construction.html
# https://corp.w-nexco.co.jp/procurement/library/rsslist/condition.html
SOURCE_FEEDS = {
    "一般競争": {
        "本社": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002011_05_02.xml",
        "関西": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002011_10_02.xml",
        "中国": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002011_15_02.xml",
        "四国": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002011_20_02.xml",
        "九州": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002011_25_02.xml",
    },
    "条件付一般競争": {
        "本社": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002012_05_02.xml",
        "関西": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002012_10_02.xml",
        "中国": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002012_15_02.xml",
        "四国": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002012_20_02.xml",
        "九州": "https://www.epi-asp.fwd.ne.jp/rss/7020/construction_1002012_25_02.xml",
    },
}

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
SKIP_WORDS = UPDATE_WORDS[:]


def clean(value):
    value = unescape(value or "")
    value = re.sub(r"<[^>]+>", " ", value)
    value = value.replace("\xa0", " ")
    return re.sub(r"\s+", " ", value).strip()


def fetch_url(url, retries=3, timeout=15):
    last_error = None
    for attempt in range(retries):
        tls_options = []
        if attempt > 0:
            tls_options.extend(["--tlsv1.2", "--tls-max", "1.2"])
        if attempt > 1:
            tls_options.append("--ipv4")

        try:
            response = subprocess.run(
                [
                    "curl",
                    "--fail",
                    "--location",
                    "--silent",
                    "--show-error",
                    "--http1.1",
                    "--max-time",
                    str(timeout),
                    "--retry",
                    "2",
                    "--retry-all-errors",
                    "--retry-delay",
                    "2",
                    "--user-agent",
                    "Mozilla/5.0",
                    "--header",
                    "Accept: application/rss+xml, application/xml;q=0.9, */*;q=0.8",
                    *tls_options,
                    url,
                ],
                check=True,
                capture_output=True,
                timeout=timeout + 2,
            )
            return response.stdout
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
                stderr = exc.stderr.decode("utf-8", errors="replace").strip()
                last_error = f"curl exit {exc.returncode}: {stderr}"
            else:
                last_error = exc
            if attempt + 1 < retries:
                time.sleep(2 ** attempt)
    try:
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except (urllib.error.URLError, OSError) as exc:
        last_error = f"{last_error}; urllib fallback failed: {exc}"
    raise RuntimeError(f"RSS取得失敗 ({retries}回): {last_error}")


def fetch_page_text(url):
    if not url:
        return ""
    try:
        raw = fetch_url(url)
        # 文字コードはUTF-8を優先し、読めない文字は置換
        return clean(raw.decode("utf-8", errors="replace"))
    except Exception:
        return ""


def normalize_date(value):
    if not value:
        return ""
    value = str(value).strip()

    # 西暦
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

    # 和暦（令和・平成）
    era_patterns = [
        (r"令和\s*(元|\d+)\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?", 2018),
        (r"平成\s*(元|\d+)\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?", 1988),
    ]
    for pattern, offset in era_patterns:
        match = re.search(pattern, value)
        if match:
            era_year = 1 if match.group(1) == "元" else int(match.group(1))
            month, day = int(match.group(2)), int(match.group(3))
            try:
                return dt.date(offset + era_year, month, day).strftime("%Y/%m/%d")
            except ValueError:
                return ""
    return ""


def extract_date(source, labels):
    for label in labels:
        pattern = (
            re.escape(label)
            + r"\s*[:：]?\s*"
            + r"((?:20\d{2}[年/\-.]\s*\d{1,2}[月/\-.]\s*\d{1,2}日?)"
            + r"|(?:令和\s*(?:元|\d+)\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日?)"
            + r"|(?:平成\s*(?:元|\d+)\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日?))"
        )
        match = re.search(pattern, source)
        if match:
            result = normalize_date(match.group(1))
            if result:
                return result
    return ""


def extract_location(source):
    found = []
    for match in PREF_RE.finditer(source or ""):
        prefecture = match.group(0)
        if prefecture not in found:
            found.append(prefecture)
    return "・".join(found)


def feed_item_date(item):
    date_fields = (
        "pubDate",
        "date",
        "{http://purl.org/dc/elements/1.1/}date",
    )
    for field in date_fields:
        value = clean(item.findtext(field, ""))
        if not value:
            continue

        try:
            parsed = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            parsed = None

        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=JST)
            return parsed.astimezone(JST).date().strftime("%Y/%m/%d")

        normalized = normalize_date(value)
        if normalized:
            return normalized
    return ""


def is_update(title, desc):
    if any(word in (title or "") for word in UPDATE_WORDS):
        return True
    if any(word in (desc or "") for word in SKIP_WORDS):
        return True
    return False


def get_fields(item, branch, bid_type):
    title = clean(item.findtext("title", ""))
    desc = clean(item.findtext("description", ""))
    link = clean(item.findtext("link", ""))

    page = fetch_page_text(link)
    source = desc + " " + page

    announcement = extract_date(
        source, ["公告日", "公告年月日", "公示日"]
    )
    if not announcement:
        announcement = feed_item_date(item)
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
        "発注支社": branch,
        "入札方式": bid_type,
        "URL": link,
        "概要": desc,
    }


def make_key(item, title):
    link = clean(item.findtext("link", ""))
    base = link if link else title
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def run(feed_items, state, now=None):
    """複数RSSから案件を取り込み、stateを更新する。"""
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(JST).date().strftime("%Y/%m/%d")
    target_dates = {
        today,
        (now.astimezone(JST).date() - dt.timedelta(days=1)).strftime("%Y/%m/%d"),
    }

    state = state or {}
    cases = state.setdefault("cases", {})
    events = state.setdefault("events", [])
    seen = state.setdefault("seen_items", [])

    for item, branch, bid_type in feed_items:
        title = clean(item.findtext("title", ""))
        desc = clean(item.findtext("description", ""))

        if is_update(title, desc):
            continue

        key = make_key(item, title)
        if key in seen:
            continue

        fields = get_fields(item, branch, bid_type)

        # 公告日または公開日が本日または前日と確認できた案件だけ登録
        if fields["公告日"] not in target_dates:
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
            "発注支社": fields["発注支社"],
            "入札方式": fields["入札方式"],
            "URL": fields["URL"],
        })
        seen.append(key)

    return state


def read_feed_items():
    all_items = []
    failures = []

    def read_feed(bid_type, branch, url):
        candidates = [url]
        if url.startswith("https://www.epi-asp.fwd.ne.jp/"):
            candidates.insert(0, url.replace(
                "https://www.epi-asp.fwd.ne.jp/",
                "http://www.epi-asp.fwd.ne.jp/",
                1,
            ))

        last_error = None
        xml_bytes = None
        for candidate in candidates:
            try:
                xml_bytes = fetch_url(candidate)
                break
            except Exception as exc:
                last_error = exc
        if xml_bytes is None:
            raise RuntimeError(f"{last_error}")
        root = ET.fromstring(xml_bytes)
        return [
            (item, branch, bid_type)
            for item in root.findall(".//item")
        ]

    feed_count = sum(len(branches) for branches in SOURCE_FEEDS.values())
    with ThreadPoolExecutor(max_workers=1) as executor:
        futures = {
            executor.submit(read_feed, bid_type, branch, url): (bid_type, branch)
            for bid_type, branches in SOURCE_FEEDS.items()
            for branch, url in branches.items()
        }
        for future in as_completed(futures):
            bid_type, branch = futures[future]
            try:
                all_items.extend(future.result())
            except Exception as exc:
                failures.append(f"{bid_type}/{branch}: {exc}")
    if failures:
        print("一部のNEXCO西日本RSS取得に失敗しました:")
        for failure in failures:
            print("  - " + failure)
    if failures and not all_items:
        raise RuntimeError("NEXCO西日本の公式RSSが全て取得できませんでした")
    return all_items


def write(state, now=None):
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(JST).date().strftime("%Y/%m/%d")
    target_dates = {
        today,
        (now.astimezone(JST).date() - dt.timedelta(days=1)).strftime("%Y/%m/%d"),
    }

    docs = Path("docs")
    docs.mkdir(exist_ok=True)

    items = []
    for event in state.get("events", []):
        dates = event.get("日付情報", {})
        if dates.get("公告日") not in target_dates:
            continue

        title = escape(event.get("案件名", ""))
        url = escape(event.get("URL", ""))
        location = escape(event.get("施工場所", ""))
        branch = escape(event.get("発注支社", ""))
        bid_type = escape(event.get("入札方式", ""))

        description = (
            "公告日: " + escape(dates.get("公告日", ""))
            + " / 開札日: " + escape(dates.get("開札日", ""))
            + " / 参加受付期限: " + escape(dates.get("参加受付期限", ""))
            + " / 施工場所: " + location
            + " / 発注支社: " + branch
            + " / 入札方式: " + bid_type
        )
        items.append(
            "<item>"
            f"<title>{title}</title>"
            f"<description>{description}</description>"
            f"<link>{url}</link>"
            f"<guid>{url or title}</guid>"
            "</item>"
        )

    rss = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel>'
        '<title>NEXCO西日本 舗装工事公告情報</title>'
        '<link>https://corp.w-nexco.co.jp/procurement/library/</link>'
        '<description>本日公告されたNEXCO西日本の舗装工事（一般競争・条件付一般競争）</description>'
        + "".join(items)
        + "</channel></rss>"
    )

    (docs / "west.xml").write_text(rss, encoding="utf-8")
    Path("state_west.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


def main():
    try:
        feed_items = read_feed_items()
    except Exception as exc:
        raise RuntimeError(f"NEXCO西日本RSSの取得に失敗しました: {exc}") from exc

    state_path = Path("state_west.json")
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    else:
        state = {}

    state = run(feed_items, state)
    write(state)


if __name__ == "__main__":
    main()
