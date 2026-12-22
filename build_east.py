"""NEXCO東日本 舗装工事 RSS monitor."""

import datetime as dt
import email.utils
import hashlib
import json
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from html import unescape
from pathlib import Path
from xml.sax.saxutils import escape

import build_west


JST = build_west.JST
SOURCE_FEEDS = {
    "本社": "https://www.e-nexco.co.jp/bids/public_notice/const_hq/const_hq.xml",
    "北海道": "https://www.e-nexco.co.jp/bids/public_notice/const_hokkaido/const_hokkaido.xml",
    "東北": "https://www.e-nexco.co.jp/bids/public_notice/const_tohoku/const_tohoku.xml",
    "関東": "https://www.e-nexco.co.jp/bids/public_notice/const_kanto/const_kanto.xml",
    "新潟": "https://www.e-nexco.co.jp/bids/public_notice/const_niigata/const_niigata.xml",
}


def fetch_url(url, retries=2, timeout=15):
    last_error = None
    for attempt in range(retries):
        try:
            response = subprocess.run(
                [
                    "curl",
                    "--fail",
                    "--location",
                    "--silent",
                    "--show-error",
                    "--max-time",
                    str(timeout),
                    "--user-agent",
                    "Mozilla/5.0",
                    "--header",
                    "Accept: application/rss+xml, application/xml;q=0.9, */*;q=0.8",
                    url,
                ],
                check=True,
                capture_output=True,
                timeout=timeout + 2,
            )
            return response.stdout
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"取得失敗 ({retries}回): {last_error}") from last_error


def is_paving(title, desc):
    source = (title + " " + desc).replace(" ", "")
    return any(word in source for word in ("舗装", "アスファルト", "路面補修"))


def extract_pdf_text(url):
    if not url:
        return ""
    try:
        pdf = fetch_url(url, retries=1, timeout=10)
        if not pdf:
            return ""
        with tempfile.NamedTemporaryFile(suffix=".pdf") as temp:
            temp.write(pdf)
            temp.flush()
            result = subprocess.run(
                ["pdftotext", "-layout", temp.name, "-"],
                check=True,
                capture_output=True,
                timeout=20,
            )
            return build_west.clean(
                result.stdout.decode("utf-8", errors="replace")
            )
    except (RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
        print(f"PDF取得・解析失敗 ({url}): {exc}")
        return ""


def feed_item_date(item):
    date_fields = (
        "pubDate",
        "date",
        "{http://purl.org/dc/elements/1.1/}date",
    )
    for field in date_fields:
        value = build_west.clean(item.findtext(field, ""))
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

        normalized = build_west.normalize_date(value)
        if normalized:
            return normalized
    return ""


def make_key(item, title):
    link = build_west.clean(item.findtext("link", ""))
    base = link if link else title
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def run(feed_items, state, now=None):
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(JST).date().strftime("%Y/%m/%d")

    state = state or {}
    cases = state.setdefault("cases", {})
    events = state.setdefault("events", [])
    seen = state.setdefault("seen_items", [])

    candidates = []
    skipped_old = 0
    for item, branch in feed_items:
        title = build_west.clean(item.findtext("title", ""))
        desc = build_west.clean(item.findtext("description", ""))
        link = build_west.clean(item.findtext("link", ""))
        is_pdf = link.lower().split("?", 1)[0].endswith(".pdf")

        if (not is_paving(title, desc) and not is_pdf) or build_west.is_update(title, desc):
            continue

        key = make_key(item, title)
        if key in seen:
            continue

        desc_announcement = build_west.extract_date(
            desc, ["公告日", "公告年月日", "公示日"]
        )
        item_date = feed_item_date(item)
        if desc_announcement and desc_announcement != today:
            skipped_old += 1
            continue
        if not desc_announcement and item_date and item_date != today:
            skipped_old += 1
            continue

        candidates.append((item, branch, title, desc, key, item_date))

    def extract_fields(candidate):
        item, branch, title, desc, key, item_date = candidate
        link = build_west.clean(item.findtext("link", ""))
        page = ""
        is_pdf = link.lower().split("?", 1)[0].endswith(".pdf")
        if link and not is_pdf:
            try:
                page = build_west.clean(
                    fetch_url(link, retries=1, timeout=10).decode(
                        "utf-8", errors="replace"
                    )
                )
            except RuntimeError as exc:
                print(f"詳細ページ取得失敗 ({link}): {exc}")
        elif is_pdf and not is_paving(title, desc):
            page = extract_pdf_text(link)

        source = desc + " " + page
        if not is_paving(title, source):
            return key, None
        announcement = build_west.extract_date(
            source, ["公告日", "公告年月日", "公示日"]
        )
        fields = {
            "案件名": title,
            "公告日": announcement or item_date,
            "開札日": build_west.extract_date(
                source, ["開札日", "開札日時", "入札日"]
            ),
            "参加受付期限": build_west.extract_date(
                source, ["参加受付期限", "参加申請期限", "申請期限"]
            ),
            "施工場所": build_west.extract_location(source),
            "発注支社": branch,
            "URL": link,
        }
        return key, fields

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [
            executor.submit(extract_fields, candidate)
            for candidate in candidates
        ]
        results = []
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as exc:
                print(f"東日本案件の解析に失敗しました: {exc}")

    missing_announcement_date = 0
    not_today = 0
    added = 0
    for key, fields in results:
        if fields is None:
            continue
        if not fields["公告日"]:
            missing_announcement_date += 1
            continue
        if fields["公告日"] != today:
            not_today += 1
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
            "URL": fields["URL"],
        })
        seen.append(key)
        added += 1

    print(
        "東日本RSS処理結果: "
        f"取得項目={len(feed_items)}, 舗装候補={len(candidates)}, "
        f"公告日で事前除外={skipped_old}, "
        f"公告日不明={missing_announcement_date}, "
        f"当日以外={not_today}, 当日追加={added}"
    )

    return state


def read_feed_items():
    all_items = []
    failures = []

    def read_feed(branch, url):
        root = ET.fromstring(fetch_url(url))
        return [(item, branch) for item in root.findall(".//item")]

    with ThreadPoolExecutor(max_workers=max(1, len(SOURCE_FEEDS))) as executor:
        futures = {
            executor.submit(read_feed, branch, url): branch
            for branch, url in SOURCE_FEEDS.items()
        }
        for future in as_completed(futures):
            branch = futures[future]
            try:
                all_items.extend(future.result())
            except Exception as exc:
                failures.append(f"{branch}: {exc}")

    if failures:
        print("一部のNEXCO東日本RSS取得に失敗しました:")
        for failure in failures:
            print("  - " + failure)
    if failures and not all_items:
        raise RuntimeError("NEXCO東日本の公式RSSが全て取得できませんでした")
    return all_items


def write(state, now=None):
    if now is None:
        now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(JST).date().strftime("%Y/%m/%d")

    docs = Path("docs")
    docs.mkdir(exist_ok=True)

    items = []
    for event in state.get("events", []):
        dates = event.get("日付情報", {})
        if dates.get("公告日") != today:
            continue

        title = escape(unescape(event.get("案件名", "")))
        url = escape(event.get("URL", ""))
        location = escape(event.get("施工場所", ""))
        branch = escape(event.get("発注支社", ""))
        description = (
            "公告日: " + escape(dates.get("公告日", ""))
            + " / 開札日: " + escape(dates.get("開札日", ""))
            + " / 参加受付期限: " + escape(dates.get("参加受付期限", ""))
            + " / 施工場所: " + location
            + " / 発注支社: " + branch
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
        '<title>NEXCO東日本 舗装工事公告情報</title>'
        '<link>https://www.e-nexco.co.jp/bids/public_notice/</link>'
        '<description>本日公告されたNEXCO東日本の舗装関連工事</description>'
        + "".join(items)
        + "</channel></rss>"
    )

    (docs / "east.xml").write_text(rss, encoding="utf-8")
    Path("state_east.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main():
    feed_items = read_feed_items()
    state_path = Path("state_east.json")
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            state = {}
    else:
        state = {}

    write(run(feed_items, state))


if __name__ == "__main__":
    main()
