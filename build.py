"""NEXCO paving RSS monitor. Python 3.12, standard library only."""
import datetime as dt
import email.utils
import hashlib
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse, parse_qs

SOURCE = 'https://contract.c-nexco.co.jp/notice/rss/construction_02.xml'
STATE = Path(os.getenv('RSS_STATE', 'state.json'))
OUT = Path(os.getenv('RSS_OUT', 'docs'))
JST = dt.timezone(dt.timedelta(hours=9))
NOW = dt.datetime.now(dt.timezone.utc)
NOTE = re.compile(r'【([^】]*)】')
SKIP = re.compile(r'質問|回答|落札|契約|結果|見積|交付図書|正誤表|その他')
CHANGE = re.compile(r'訂正|変更|取消|中止|延期|更新')
DATE = r'((?:20\d{2}[/.-]\d{1,2}[/.-]\d{1,2})|(?:令和\d{1,2}年\d{1,2}月\d{1,2}日))'


def text(node, tag):
    child = node.find(tag)
    return ''.join(child.itertext()).strip() if child is not None else ''


def normalize(s):
    s = NOTE.sub('', s)
    return re.sub(r'[\s\u3000]+', '', s).translate(str.maketrans('（）', '()')).casefold()


def extract(label, s):
    m = re.search(r'(?:' + label + r')\s*[：:]?\s*' + DATE, s)
    return m.group(1) if m else ''


def parse_date(item):
    try:
        d = email.utils.parsedate_to_datetime(text(item, 'pubDate'))
        return d.replace(tzinfo=JST).astimezone(dt.timezone.utc) if d.tzinfo is None else d.astimezone(dt.timezone.utc)
    except (ValueError, TypeError, AttributeError):
        return None


def official_id(item):
    # Only recognized tender-number query parameters, never a volatile RSS GUID.
    for raw in (text(item, 'link'), text(item, 'guid')):
        params = parse_qs(urlparse(raw).query)
        for name in ('ankenNo', 'anken_no', 'koujiNo', 'kouji_no', 'bidNo', 'bid_no'):
            if params.get(name): return name + ':' + params[name][0]
    return ''


def classify(title):
    notes = NOTE.findall(title)
    if any(SKIP.search(n) for n in notes): return 'ignore'
    if any(CHANGE.search(n) for n in notes): return 'change'
    if not notes or any('入札公告' in n or '新規' in n for n in notes): return 'new'
    return 'ignore'


def fields(item):
    title, desc = text(item,'title'), text(item,'description')
    return {'案件名':NOTE.sub('', title).strip(),
            '公告日':extract('公告日|入札公告日', title+' '+desc),
            '開札日':extract('開札日時|開札日',desc),
            '参加受付期限':extract('参加受付期限|参加申請(?:書)?(?:受付)?期限|申請期限|受付期限',desc),
            'URL':text(item,'link'), '概要':desc}


def run(xml_bytes, state, now=NOW):
    root = ET.fromstring(xml_bytes)
    items = root.findall('./channel/item')
    if not items: raise ValueError('RSSにitemがありません。更新せず終了します。')
    state.setdefault('cases', {}); state.setdefault('events', [])
    state.setdefault('seen_items', [])
    seen = set(state['seen_items'])
    # Only process items that have a parseable RSS timestamp; do not silently substitute current time.
    for item in sorted(items, key=lambda x: parse_date(x) or dt.datetime.min.replace(tzinfo=dt.timezone.utc)):
        published = parse_date(item)
        if published is None: continue
        title = text(item,'title')
        kind = classify(title)
        if kind == 'ignore': continue
        ident = official_id(item)
        norm = normalize(title)
        # Use official ID if available; otherwise exact normalized project title.
        key = 'id:'+ident if ident else 'name:'+hashlib.sha256(norm.encode()).hexdigest()[:24]
        # Reconcile name-based existing record with a later official identifier.
        namekey = 'name:'+hashlib.sha256(norm.encode()).hexdigest()[:24]
        if ident and key not in state['cases'] and namekey in state['cases']:
            state['cases'][key] = state['cases'].pop(namekey)
            for event in state['events']:
                if event['案件ID'] == namekey: event['案件ID'] = key
        previous = state['cases'].get(key)
        if kind == 'change' and previous is None:
            # Unknown original: do not falsely claim this is a new tender.
            continue
        f = fields(item)
        # Preserve known values when update RSS omits them.
        merged = {**previous, **{k:v for k,v in f.items() if v}} if previous else f
        # Changes in RSS descriptions or URLs alone should not trigger repeated notifications.
        watch = ('案件名','公告日','開札日','参加受付期限','状態')
        status = '取消' if re.search('取消|中止',title) else '有効'
        merged['状態'] = status
        differences = {k:{'変更前':(previous or {}).get(k,''),'変更後':merged.get(k,'')}
                       for k in watch if (previous or {}).get(k,'') != merged.get(k,'')}
        # Unique source entry fingerprint; persists across runs.
        fingerprint = hashlib.sha256((text(item,'guid')+'|'+text(item,'link')+'|'+title+'|'+text(item,'description')+'|'+published.isoformat()).encode()).hexdigest()
        if fingerprint in seen: continue
        seen.add(fingerprint)
        if not differences and previous is not None: continue
        if previous is None:
            event_type = '新規'
        elif status == '取消':
            event_type = '取消'
        else:
            event_type = '変更'
        state['cases'][key] = merged
        state['events'].append({'案件ID':key,'種別':event_type,'検出日時':now.isoformat(),
                                '配信日時':published.isoformat(),'変更内容':differences,
                                '案件名':merged['案件名'],'URL':merged['URL']})
    state['seen_items'] = sorted(seen)
    return state


def write(state, now=NOW):
    OUT.mkdir(parents=True,exist_ok=True)
    STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
    for filename,key in [('cases.json','cases'),('history.json','events')]:
        (OUT/filename).write_text(json.dumps(state[key],ensure_ascii=False,indent=2),encoding='utf-8')
    rss=ET.Element('rss',version='2.0'); ch=ET.SubElement(rss,'channel')
    for k,v in [('title','NEXCO中日本 舗装工事 新規公告・変更履歴'),('link',SOURCE),('description','新規・変更・取消。直近14日間に検出した通知'),('language','ja'),('lastBuildDate',email.utils.format_datetime(now))]:
        ET.SubElement(ch,k).text=v
    for i,e in reversed(list(enumerate(state['events']))):
        when=dt.datetime.fromisoformat(e['検出日時'])
        if when < now-dt.timedelta(days=14): continue
        item=ET.SubElement(ch,'item')
        ET.SubElement(item,'title').text=f"【{e['種別']}】{e['案件名']}"
        ET.SubElement(item,'link').text=e['URL'] or SOURCE
        ET.SubElement(item,'guid',isPermaLink='false').text=f"{e['案件ID']}-{i}"
        ET.SubElement(item,'pubDate').text=email.utils.format_datetime(when)
        ET.SubElement(item,'description').text=' / '.join(f"{k}: {v['変更前'] or '未記載'} → {v['変更後'] or '未記載'}" for k,v in e['変更内容'].items())
    ET.indent(rss,space='  ')
    ET.ElementTree(rss).write(OUT/'rss.xml',encoding='utf-8',xml_declaration=True)


def main():
    state=json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {}
    req=urllib.request.Request(SOURCE,headers={'User-Agent':'NEXCO-Paving-RSS-Monitor/1.0'})
    with urllib.request.urlopen(req,timeout=30) as response: xml=response.read()
    write(run(xml,state))
    print(f"Cases: {len(state['cases'])}; events: {len(state['events'])}")

if __name__=='__main__': main()
