"""NEXCO東日本 舗装工事 RSS monitor."""

import datetime as dt
import hashlib
import json
import xml.etree.ElementTree as ET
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


def is_paving(title, desc):
    source = (title + " " + desc).replace(" ", "")
    return any(word in source for word in ("舗装", "路面補修"))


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

    for item, branch in feed_items:
        title = build_west.clean(item.findtext("title", ""))
        desc = build_west.clean(item.findtext("description", ""))

        if not is_paving(title, desc) or build_west.is_update(title, desc):
            continue

        key = make_key(item, title)
        if key in seen:
            continue

        fields = build_west.get_fields(item, branch, "入札公告")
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
            "発注支社": fields["発注支社"],
            "URL": fields["URL"],
        })
        seen.append(key)

    return state


def read_feed_items():
    all_items = []
    failures = []
    for branch, url in SOURCE_FEEDS.items():
        try:
            root = ET.fromstring(build_west.fetch_url(url))
        except Exception as exc:
            failures.append(f"{branch}: {exc}")
            continue
        all_items.extend((item, branch) for item in root.findall(".//item"))

    if failures:
        print("一部のNEXCO東日本RSS取得に失敗しました:")
        for failure in failures:
            print("  - " + failure)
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
