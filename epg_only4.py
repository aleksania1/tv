#!/usr/bin/env python3
"""EPG для платнага плэйліста only4.

Плэйліст правайдара не публікуецца: бярэцца толькі спіс каналаў (група, tvg-id, назва)
з only4/channels.tsv або, калі зададзены сакрэт ONLY4_M3U, з самога плэйліста.
Спасылкі на патокі і ключ нікуды не пішуцца.

Што робіць:
1. Праграма правайдара (1lot.tv) па tvg-id — аснова, бо па ёй працуе архіў.
2. Дзе ў правайдара пуста, tvg-id="no_epg" або праграма скончылася — дабірае з іншых
   крыніц па назве канала (наш epg.xml.gz, epgshare01, iptvx, мінулы выпуск гэтага файла).
3. Для каналаў з tvg-id праграма пішацца пад гэтым id, для no_epg — пад дакладнай
   назвай канала, каб OTT Navigator знайшоў яе па назве.
4. Правярае: зрух часу і несупадзенне праграмы правайдара з іншай крыніцай,
   зрух каналаў «+2/+4/+7», адзін tvg-id на розныя каналы, дзіркі і накладкі.
   Вынік — only4-report.txt і only4-report.json.
"""
import argparse, bisect, csv, difflib, glob, gzip, json, os, re, sys, urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict, Counter
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import canon

# ---------------------------------------------------------------- НАЛАДЫ
PROVIDER_EPG = 'http://1lot.tv/epg/epg.xml'
ALT_SOURCES = [            # (URL, краіны па змаўчанні)
    ('https://epgshare01.online/epgshare01/epg_ripper_IT1.xml.gz', {'IT'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_PL1.xml.gz', {'PL'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz', {'DE', 'AT', 'CH'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz', {'UK'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_NL1.xml.gz', {'NL'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_PT1.xml.gz', {'PT'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_US_SPORTS1.xml.gz', {'US'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz', {'US'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_AT1.xml.gz', {'AT', 'DE'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_CH1.xml.gz', {'CH', 'DE'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_UA1.xml.gz', {'UA'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_KZ1.xml.gz', {'KZ'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_BG1.xml.gz', {'BG'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_RO1.xml.gz', {'RO'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_RO2.xml.gz', {'RO'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_CZ1.xml.gz', {'CZ'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_SK1.xml.gz', {'SK'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_RS1.xml.gz', {'RS'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_SE1.xml.gz', {'SE'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_LT1.xml.gz', {'LT'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_LV1.xml.gz', {'LV'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_HK1.xml.gz', {'HK'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_IE1.xml.gz', {'UK', 'IE'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_SPORTKLUB1.xml.gz', set()),
    ('https://epgshare01.online/epgshare01/epg_ripper_MUSICBOX1.xml.gz', set()),
    ('https://epgshare01.online/epgshare01/epg_ripper_DELUXEMUSIC1.xml.gz', {'DE'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_TBNPLUS1.xml.gz', set()),
    ('https://epgshare01.online/epgshare01/epg_ripper_viva-russia.ru.xml.gz', {'RU'}),
    ('https://iptvx.one/epg/epg_noarch.xml.gz', {'RU', 'BY', 'UA', 'KZ'}),
    ('https://iptvx.one/epg/epg.xml.gz', {'RU', 'BY', 'UA', 'KZ'}),
    ('http://epg.it999.ru/epg.xml.gz', {'RU', 'BY', 'UA', 'KZ'}),
    ('http://epg.it999.ru/edem.xml.gz', {'RU', 'BY', 'UA', 'KZ'}),
    ('https://epg.team/7.3.xml', set()),                 # назвы з краінай: «PL: TVP Historia»; падрабязная праграма Okko
    ('http://iptv-content.rv77.pw/guide.xml', set()),    # назвы з краінай: «Sky Cinema Action HD [DE]»
]
SKIP_GROUPS = {'ХХХ', 'XXX'}
GROUP_CC = {'Polska': 'PL', 'Deutsch': 'DE', 'Italy': 'IT', 'UK': 'UK', 'Netherlands': 'NL',
            'Українські': 'UA', 'Белорусские': 'BY', 'Казахские': 'KZ'}
CC_EQUIV = {'UK': {'UK', 'GB'}, 'GB': {'UK', 'GB'}, 'DE': {'DE', 'AT', 'CH'}}
RU_LIKE = {'RU', 'BY', 'UA', 'KZ'}   # каналы без краіны — рускамоўныя версіі, чужыя краіны для іх не бяром
CYR_CC = {'RU', 'BY', 'UA', 'KZ', 'BG', 'RS', 'MK'}   # краіны з кірыліцай
NAME_CC = re.compile(r'\b(PT|CZ|SE|BG|RO|NL|US|UK|DE|IT|PL|KZ)\b|\((CZ|PT|BG|RO|RU)\)')
NAME_ALIASES = {           # назва ў плэйлісце -> іншыя назвы таго ж канала
    'One HD [DE]': ['ONE', 'ARD One'],
    'Russian Extreme Ultra': ['Russian Extreme UHD'],
    'Clarity4K КосмоМир': ['Clarity4K Космомир 2'],
    'Мастер Шеф Битва Сезонів': ['Olsib МастерШеф. Битва сезонів UA FHD'],
    'RTL Live HD [DE]': ['RTL', 'RTL Television'],
    'Pro 7 HD [DE]': ['ProSieben'], 'Pro 7 Fun HD [DE]': ['ProSieben Fun'],
    'Pro 7 Maxx HD [DE]': ['ProSieben Maxx'], 'N 24 Doku HD [DE]': ['N24 Doku', 'WELT Doku'],
    'ZDF Info HD [DE]': ['ZDFinfo'], 'ZDF Neo HD [DE]': ['ZDFneo'], 'Welt HD [DE]': ['WELT'],
    'Kabel Eins HD [DE]': ['Kabel 1'], 'Kabel Eins Doku HD [DE]': ['Kabel 1 Doku'],
    'Kabel Eins Classic HD [DE]': ['Kabel 1 Classics'], 'RTL Zwei HD [DE]': ['RTL II', 'RTL2'],
    'SAT 1 Gold HD [DE]': ['Sat.1 Gold'], 'SAT 1 Emotions HD [DE]': ['Sat.1 Emotions'],
    'SAT 1 HD [DE]': ['Sat.1'], 'Spiegel Geschichte HD [DE]': ['Spiegel Geschichte'],
    'Curiosity by Spiegel HD [DE]': ['Curiosity Channel', 'Spiegel Wissen'],
    'ORF 1 HD [DE]': ['ORF1', 'ORF eins'], 'ORF 2 HD [DE]': ['ORF2'],
    'Servus TV MotorSport HD [DE]': ['ServusTV'],
    'Bibel TV Echt Jetzt HD [DE]': ['Bibel TV'], 'Bibel TV Impuls HD [DE]': ['Bibel TV Impuls'],
    'La 5 HD [IT]': ['La5'], '20 Mediaset HD [IT]': ['20', 'Mediaset 20', 'Twenty'],
    'TgCom 24 HD [IT]': ['TGCom24', 'Tgcom 24'], 'Warner Bros.-Nove HD [IT]': ['Nove'],
    'Warner Bros.-Discovery HD [IT]': ['Discovery Channel'],
    'Warner Bros.-Food Network HD [IT]': ['Food Network'],
    'Warner Bros.-HGTV [IT]': ['HGTV'], 'Warner Bros.-RealTime [IT]': ['Real Time'],
    'Warner Bros.-Discovery Turbo HD [IT]': ['Motor Trend', 'Discovery Turbo'],
    'UniNettuno University TV [IT]': ['UniNettuno'], 'RTL 102.5 Traffic HD [IT]': ['RTL 102.5 Traffic'],
    'Radio Italia Trend TV HD [IT]': ['Radio Italia Trend'],
    'Viasat Epic Drama [PL]': ['Epic Drama'], 'Stopklatka TV [PL]': ['Stopklatka'],
    'TV Kujavy  [PL]': ['TV Kujawy'], 'TBN Polska [PL]': ['TBN Polska'],
    'Home TV [PL]': ['Home TV'], 'TVP HD [PL]': ['TVP HD'],
    'Viasat Explorer [PL]': ['Viasat Explore', 'Viasat Explorer HD'], 'Viasat Nature [PL]': ['Viasat Nature HD', 'Viasat Nature PL', 'Polsat Viasat Nature'],
    'National Geographic Wild HD [PL]': ['Nat Geo Wild', 'NatGeo Wild'], 'Canal+ 360 HD [PL]': ['Canal+ 360', 'CANAL+ Family'],
    'RTL 102.5 Traffic HD [IT]': ['RTL 102.5', 'RTL 102.5 TV', 'RTL 102.5 HD'],
    'Eleven Sports 4K [PL]': ['Eleven Sports 1'],   # 4K паказвае тыя ж трансляцыі, што Eleven 1
    'Sky Sports News HD': ['Sky Sport News', 'Sky Sport News HD'], 'Sky Sports Mix HD': ['Sky Sport Mix'],   # эфір нямецкі (праверана 02.01.2027)
    'ТелеКафе': ['Телекафе'],
}
FIX_SHIFT = True           # папраўляць зрух часу ў праграме правайдара, калі ён надзейна вызначаны
CC_OVERRIDES = {          # краіна канала, калі tvg-id правайдара падманвае (Sky у групе «Спорт»)
    'Sky Sports Mix HD': 'DE', 'Sky Sports Main Event HD': 'UK', 'Sky Sports Racing HD': 'UK',
    'Sky Sports Football': 'UK', 'Sky Sports News HD': 'DE', 'Sky Sport Top Event HD': 'DE',
    'Sky Sport F1 HD': 'DE', 'Sky Sport Tennis HD': 'DE', 'Sky Sport Bundesliga HD': 'DE',
}
NO_EPG_TITLE = 'Праграмы няма'
LIVE_MARK = '⋗ '                  # такі знак перад назвай Навігатар паказвае як «прамы эфір»
DAYS_BACK = 5              # колькі дзён мінулага трымаць (для архіва)
DAYS_AHEAD = 4
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36'
# ----------------------------------------------------------------------

NOW = datetime.now(timezone.utc)
LO, HI = NOW - timedelta(days=DAYS_BACK), NOW + timedelta(days=DAYS_AHEAD)
TAG_RE = re.compile(r'\s*\[([A-Z]{2})\]\s*')

def esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')

def is_noepg(i):
    return not i or i.lower().startswith('no_epg')

def clean_name(n):
    n = TAG_RE.sub(' ', n)
    n = re.sub(r'\((orig|50 fps_5\.1|2\.0|без гарантии|50fps)\)|\b50fps\b', ' ', n, flags=re.I)
    n = re.sub(r'^Warner Bros\.-', '', n)
    return n.strip()

NAME_ONLY = {              # назва ў плэйлісце -> праграму браць ТОЛЬКІ пад гэтымі назвамі
    'ТНТ International HD [KZ]': ['ТНТ (+2)'],   # казахстанскі эфір ідзе па сетцы ТНТ +2 (з казахскімі блокамі)
}

def keys_for(name):
    if name in NAME_ONLY:
        return {canon(clean_name(a)) for a in NAME_ONLY[name]}
    ks = {canon(clean_name(name))}
    for a in NAME_ALIASES.get(name, []):
        ks.add(canon(a))
    return {k for k in ks if k}

def cc_ok(cand, cc):
    if not cc: return not cand or cand <= RU_LIKE
    return bool(cand & CC_EQUIV.get(cc, {cc}))

KNOWN_CC = {'PL', 'DE', 'AT', 'CH', 'IT', 'UK', 'GB', 'US', 'NL', 'PT', 'CZ', 'SK', 'SE', 'BG', 'RO', 'RS',
            'KZ', 'UA', 'BY', 'RU', 'ES', 'FR', 'HK', 'MX', 'EE', 'LV', 'LT', 'CN', 'TR', 'HU', 'BE'}

def id_cc(cid):
    m = re.search(r'[.\-_]([a-z]{2})$', (cid or '').lower().split('@')[0])
    if m and m.group(1).upper() in KNOWN_CC:
        c = m.group(1).upper()
        return {'UK', 'GB'} if c in ('UK', 'GB') else {c}
    return set()

def ptime(s):
    s = (s or '').strip()
    try:
        if len(s) > 14:
            return datetime.strptime(s[:20].replace('  ', ' '), '%Y%m%d%H%M%S %z').astimezone(timezone.utc)
        return datetime.strptime(s[:14], '%Y%m%d%H%M%S').replace(tzinfo=timezone.utc)
    except ValueError:
        return None

def ftime(t):
    return t.strftime('%Y%m%d%H%M%S +0000')

# ---------------------------------------------------------------- спіс каналаў
def load_channels(tsv):
    url = os.environ.get('ONLY4_M3U', '').strip()
    rows = []
    if url:
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            text = urllib.request.urlopen(req, timeout=120).read().decode('utf-8', 'replace')
            grp = ''
            for l in text.splitlines():
                if l.startswith('#EXTINF'):
                    a = dict(re.findall(r'([\w-]+)="([^"]*)"', l.partition(',')[0]))
                    rows.append([a.get('group-title', ''), a.get('tvg-id', ''), l.rpartition(',')[2].strip()])
                elif l.startswith('#EXTGRP:') and rows and not rows[-1][0]:
                    rows[-1][0] = l[8:].strip()
            print(f'Спіс каналаў узяты з плэйліста правайдара: {len(rows)}')
        except Exception as ex:
            print('Плэйліст правайдара недаступны, бяру only4/channels.tsv:', type(ex).__name__)
            rows = []
    if not rows:
        for l in open(tsv, encoding='utf-8'):
            if l.startswith('#') or not l.strip(): continue
            p = l.rstrip('\n').split('\t')
            rows.append([p[0], p[1], p[2]])
    chans = []
    for g, i, n in rows:
        if g in SKIP_GROUPS: continue
        m = TAG_RE.search(n)
        cc = m.group(1) if m else GROUP_CC.get(g)
        if not cc and not is_noepg(i):
            cc = next(iter(id_cc(i)), None)
            if cc == 'GB': cc = 'UK'
        if not cc:
            m = NAME_CC.search(n)
            if m: cc = m.group(1) or m.group(2)
        if cc == 'RU': cc = None
        cc = CC_OVERRIDES.get(n, cc)
        chans.append({'group': g, 'tvg': i.strip(), 'name': n, 'cc': cc, 'keys': keys_for(n)})
    return chans

STREAM_SWAPS = [          # правайдар пераблытаў патокі: праграмы гэтых каналаў мяняюцца месцамі
    # ('Polsat Sport 2 [PL]', 'Polsat Sport 3 [PL]'),   # прыклад; 13.12 аказалася, што каналы не пераблытаныя
]

IPTV_OVERRIDES = {        # назва ў плэйлісце -> id iptv-org для граббера
    'RTL 102.5 Traffic HD [IT]': 'RTL1025TV.it',
    'Sky Sports Mix HD': 'SkySportMix.de',   # правайдар назваў «Sports» (як брытанскі), а эфір нямецкі
}

def map_iptv(chans, db):
    """Супастаўляе каналы only4 з базай iptv-org (па назве і краіне) — для граббера."""
    idx = {}
    for r in csv.DictReader(open(os.path.join(db, 'channels.csv'), encoding='utf-8')):
        if r.get('closed'): continue
        for n in [r['name']] + [x for x in r['alt_names'].split(';') if x]:
            idx.setdefault((canon(n), r['country']), r['id'])
    for c in chans:
        ccs = sorted(CC_EQUIV.get(c['cc'], {c['cc']})) if c['cc'] else ['RU', 'BY', 'UA', 'KZ']
        c['iptv'] = IPTV_OVERRIDES.get(c['name']) or \
            next((idx[(k, cc)] for k in sorted(c['keys']) for cc in ccs if (k, cc) in idx), None)

# ---------------------------------------------------------------- чытанне XMLTV
def download(url, fn):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=600) as r, open(fn, 'wb') as fh:
        while True:
            b = r.read(1 << 20)
            if not b: break
            fh.write(b)

def iter_xml(path):
    with open(path, 'rb') as probe:
        gz = probe.read(2) == b'\x1f\x8b'
    with (gzip.open if gz else open)(path, 'rb') as fh:
        for _, el in ET.iterparse(fh, events=('end',)):
            if el.tag in ('channel', 'programme'):
                yield el
                el.clear()

def read_source(path, want_ids, want_keys, default_cc, keep_single=False):
    """Вяртае {id крыніцы: {'names', 'cc', 'progs': [(start, stop, title, xml)]}} толькі для патрэбных."""
    chans, progs = {}, defaultdict(list)
    for el in iter_xml(path):
        cid = el.get('id') if el.tag == 'channel' else el.get('channel')
        if el.tag == 'channel':
            names = [d.text or '' for d in el.findall('display-name')]
            tag_cc = set()
            clean = []
            for n in names:
                m = re.match(r'^([A-Z]{2}):\s*', n) or TAG_RE.search(n)
                if m and m.group(1) in KNOWN_CC:
                    tag_cc |= {'UK', 'GB'} if m.group(1) in ('UK', 'GB') else {m.group(1)}
                clean.append(clean_name(re.sub(r'^[A-Z]{2}:\s*', '', n)))
            ks = {canon(n) for n in clean} - {''}
            if cid.lower() in want_ids or cid.lower().split('@')[0] in want_ids or ks & want_keys:
                chans[cid] = {'names': names, 'keys': ks, 'cc': tag_cc or id_cc(cid) or set(default_cc)}
        elif cid in chans:
            st, sp = ptime(el.get('start')), ptime(el.get('stop'))
            if not st or not sp or sp <= st or sp < LO or st > HI: continue
            t = el.find('title')
            title = (t.text or '').strip() if t is not None else ''
            el.set('start', ftime(st)); el.set('stop', ftime(sp)); el.attrib.pop('channel', None)
            progs[cid].append((st, sp, title, ET.tostring(el, encoding='unicode')))
    out = {}
    for cid, c in chans.items():
        lst = progs.get(cid, [])
        if not lst or (len({p[2] for p in lst}) <= 1 and not keep_single):   # пуста або запаўняльнік
            continue
        seen, uniq = set(), []
        for p in sorted(lst, key=lambda p: p[0]):
            if p[0] in seen: continue
            seen.add(p[0])
            uniq.append(p)
        c['progs'] = uniq
        out[cid] = c
    return out

# ---------------------------------------------------------------- параўнанне
def tnorm(s):
    s = re.sub(r'\(.*?\)|\[.*?\]|\d+\s*(сезон|серия|с\.|сер\.)|s\d+\s*e\d+|odc\.\s*\d+|ep\.?\s*\d+', ' ', s.lower())
    return canon(s)[:40]

def same_title(a, b):
    a, b = tnorm(a), tnorm(b)
    if not a or not b: return False
    return a == b or (len(a) > 4 and a in b) or (len(b) > 4 and b in a) or \
        difflib.SequenceMatcher(None, a, b).ratio() >= 0.7

def match_rate(P, A, shift_h, win_lo, win_hi):
    sh, tol = timedelta(hours=shift_h), timedelta(minutes=10)
    starts = [a[0] for a in A]
    test = [p for p in P if win_lo <= p[0] <= win_hi and (p[1] - p[0]) >= timedelta(minutes=10)]
    if not test: return 0.0, 0
    ok = 0
    for p in test:
        t = p[0] + sh
        i = bisect.bisect_left(starts, t - tol)
        while i < len(A) and A[i][0] <= t + tol:
            if same_title(p[2], A[i][2]):
                ok += 1; break
            i += 1
    return ok / len(test), len(test)

def compare(P, A):
    """Вяртае (найлепшы зрух у гадзінах, доля супадзенняў пры ім, доля пры 0, колькасць)."""
    lo = max(P[0][0], A[0][0], NOW - timedelta(days=1))
    hi = min(P[-1][1], A[-1][1], NOW + timedelta(days=1))
    if hi - lo < timedelta(hours=6): return None
    res = {s: match_rate(P, A, s, lo, hi) for s in range(-4, 5)}
    n = res[0][1]
    if n < 6: return None
    best = max(res, key=lambda s: (res[s][0], -abs(s)))
    other = max((v[0] for s, v in res.items() if s != best), default=0)
    return best, res[best][0], res[0][0], n, other

def samples(P, A, k=3):
    out = []
    for p in P:
        if p[0] < NOW: continue
        a = next((a for a in A if a[0] <= p[0] < a[1]), None)
        if a: out.append(f'{p[0]:%d.%m %H:%M} UTC: «{p[2][:40]}» / «{a[2][:40]}»')
        if len(out) >= k: break
    return out

SPORT_RE = re.compile(r'sport|спорт|espn|\bfs[12]\b|racing|dazn|eleven|arena|setanta|матч|окко|nfl|nba|nhl|tennis|golf|fight|eurosport', re.I)
NEWS_RE = re.compile(r'news|новост|новин|информ|інформ|\bcnn\b|tvn ?24|tg ?24|euronews|heute|aperto', re.I)   # на навінах «… Live» — прамы эфір
MUSIC_RE = re.compile(r'concert|stingray|mezzo|music|музык|музик|концерт|konzert|concerto', re.I)  # канцэрты амаль заўсёды ў запісе
CONCERT_RE = re.compile(r'\blive\s+(at|in|from|aus|a|da|dal|@)\b|концерт|concerto|konzert|\bconcert\b', re.I)
FILM_RE = re.compile(r'\b[хтдм]/[фсc]\b|\(\d{4}\)|\d+\s*-?я?\s*сери[яі]|сери[яі]\s*\d|\d+\s*эп\b|episod|\bS\d+\s*Ep\s*\d|\bEp\.?\s*\d', re.I)
LIVE_STRONG_RE = re.compile(r'прям(ой|ая|ий|а)\s+(эфир|ефір|трансляци|трансляці)|в\s+прямом\s+эфире|наживо|na\s+żywo|en\s+vivo|ao\s+vivo|'
                            r'en\s+direct\b|in\s+diretta|\bdiretta\b|live-übertragung|\(live\)|\[live\]|\blive:|\bLIVE\b', re.I)
LIVE_WORD_RE = re.compile(r'\blive\b', re.I)

def mark_live(xml, title, chan=''):
    """Ці перадача ў прамым эфіры. chan — група і назва канала.
    <live/> — заўсёды. Словы ў назве/падназве («Прямой эфир», «na żywo», «Live:», «LIVE») — на ўсіх каналах,
    акрамя фільмаў, серыялаў і канцэртаў. «Live» у любым месцы назвы — на спартыўных і навінавых каналах
    ці калі сама перадача спартыўная ці навінавая («ZDFsportstudio live», «ZDFheute live»); на астатніх гэта часта частка назвы («Live FashionTV», «Saturday Night Live»)."""
    if title.startswith(('⋗', '>')): return False      # ужо пазначана
    if re.search(r'<live\s*/>', xml): return True
    text = ' '.join(re.findall(r'<(?:sub-)?title[^>]*>([^<]*)<', xml))
    if FILM_RE.search(text) or CONCERT_RE.search(text) or MUSIC_RE.search(chan): return False
    for m in LIVE_STRONG_RE.finditer(text):
        t = m.group(0)
        if t.lower() == 'live' and t != 'LIVE': continue      # «Live» — правяраецца ніжэй
        return True
    return bool(LIVE_WORD_RE.search(text) and (SPORT_RE.search(chan) or NEWS_RE.search(chan + ' ' + text) or re.search(r'sport|спорт', text, re.I)))   # у назве перадачы SPORT_RE задужы: «Foo Fighters»

# від спорту ў назве на рускай, польскай, нямецкай — каб параўнаць адну перадачу на розных версіях Eurosport
SPORTS = [re.compile(x, re.I) for x in (
    r'горнолыжн|narciarstwo alpejskie|ski alpin', r'биатлон|biathlon|biatlon',
    r'прыжки на лыжах|skoki narciarskie|skispringen', r'лыжные гонки|biegi narciarskie|langlauf',
    r'двоеборь|kombinacja norweska|nordische kombination', r'снукер|snooker', r'теннис|tenis\b|tennis',
    r'вело|kolarstwo|radsport|radcross|cyclo-?cross', r'фигурн|łyżwiarstwo figurowe|eiskunstlauf',
    r'конькобеж|łyżwiarstwo szybkie|eisschnelllauf', r'шорт-?трек|short-?track', r'кёрлинг|керлинг|curling',
    r'сноуборд|snowboard', r'фристайл|freestyle|narciarstwo dowolne', r'бобсле|bobslej|\bbob', r'санный|saneczkarstwo|rodeln',
    r'футбол|piłka nożna|fußball', r'л[её]гкая атлетика|lekkoatletyka|leichtathletik', r'автоспорт|авто- и мото|мото|ралли|motor|rajd|rallye?\b',
)]

def sport_of(title):
    return next((i for i, rx in enumerate(SPORTS) if rx.search(title)), None)

MY_SOURCES = ('epg.team', 'rv77')     # крыніцы, якія даў карыстальнік — у першую чаргу
TELEMAN = 'https://www.teleman.pl'
TELEMAN_ALIAS = {'eurosport1': 'eurosport', 'elevensports4': 'eleven4', 'elevensports': 'elevensports1',
                 'polsatsport1': 'polsatsport', 'canalplussport1': 'canalplussport'}

def teleman_live(chans, days=2):
    """Польскія каналы: часы прамых эфіраў з teleman.pl (пазнака attr-live).
    chans: {cid: назва}. Вяртае {cid: [пачатак UTC, ...]}."""
    import time
    from zoneinfo import ZoneInfo
    tz = ZoneInfo('Europe/Warsaw')
    def get(url):
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'pl'})
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.read().decode('utf-8', 'replace')
    try:
        html = get(TELEMAN + '/program-tv/stacje')
    except Exception as ex:
        print('teleman.pl недаступны:', ex, file=sys.stderr); return {}
    slugs = {}
    for sl in set(re.findall(r'href="/program-tv/stacje/([A-Za-z0-9-]+)"', html)):
        slugs.setdefault(canon(sl.replace('Plus', '+').replace('-', ' ')), sl)
    res, errors = {}, 0
    today = NOW.astimezone(tz).date()
    for cid, name in chans.items():
        k = canon(clean_name(name))
        sl = slugs.get(k) or slugs.get(TELEMAN_ALIAS.get(k, ''))
        if not sl: continue
        for dd in range(days):
            day = today + timedelta(days=dd)
            try:
                page = get(f'{TELEMAN}/program-tv/stacje/{sl}?date={day:%Y-%m-%d}')
                errors = 0
            except Exception as ex:
                errors += 1
                print(f'teleman {sl} {day}: {ex}', file=sys.stderr)
                if errors >= 5: return res
                continue
            m = re.search(r'<ul class="stationItems">(.*?)</ul>', page, re.S)
            if not m: continue
            cur, prev_h = day, -1
            for li in m.group(1).split('<li')[1:]:
                t = re.search(r'<em>(\d{1,2}):(\d{2})</em>', li)
                if not t: continue
                h, mi = int(t.group(1)), int(t.group(2))
                if h < prev_h: cur = cur + timedelta(days=1)
                prev_h = h
                if 'attr-live' in li:
                    st = datetime(cur.year, cur.month, cur.day, h, mi, tzinfo=tz).astimezone(timezone.utc)
                    res.setdefault(cid, []).append(st)
            time.sleep(0.3)
    return res

def near_any(t, lst, minutes=10):
    return any(abs((t - x).total_seconds()) <= minutes * 60 for x in lst)

def shift_progs(P, h):
    d = timedelta(hours=h)
    out = []
    for st, sp, t, x in P:
        x = re.sub(r'start="[^"]*"', f'start="{ftime(st + d)}"', x, count=1)
        x = re.sub(r'stop="[^"]*"', f'stop="{ftime(sp + d)}"', x, count=1)
        out.append((st + d, sp + d, t, x))
    return out

# ---------------------------------------------------------------- зборка
def fill(base, extra):
    """Дадае з extra перадачы, што не накладаюцца на base (больш чым на 5 хвілін)."""
    if not base: return list(extra)
    res = list(base)
    iv = sorted((p[0], p[1]) for p in base)
    st = [b[0] for b in iv]
    maxlen = max(b1 - b0 for b0, b1 in iv)
    tol = timedelta(minutes=5)
    for e in extra:
        i = bisect.bisect_left(st, e[0] - maxlen)
        hit = False
        while i < len(iv) and iv[i][0] < e[1] - tol:
            if e[0] < iv[i][1] - tol: hit = True; break
            i += 1
        if not hit: res.append(e)
    res.sort(key=lambda p: p[0])
    return res

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--channels', default='only4/channels.tsv')
    ap.add_argument('--own-epg', default='site/epg.xml.gz')
    ap.add_argument('--prev', default='src/only4-prev.xml.gz')
    ap.add_argument('--cache', default='src/only4-cache')
    ap.add_argument('--out', default='site/epg-only4.xml.gz')
    ap.add_argument('--report', default='site/only4-report')
    ap.add_argument('--provider', default=PROVIDER_EPG)
    ap.add_argument('--no-alt', action='store_true')
    ap.add_argument('--db', default='src/db/data', help='база iptv-org (для граббера)')
    ap.add_argument('--guides', default='src/guides/*.xml', help='вынікі граббера iptv-org/epg')
    ap.add_argument('--grab-list', help='толькі запісаць спіс каналаў для граббера (base + only4) і выйсці')
    ap.add_argument('--base', default='src/channels.json')
    a = ap.parse_args()
    os.makedirs(a.cache, exist_ok=True)

    chans = load_channels(a.channels)
    has_db = os.path.exists(os.path.join(a.db, 'channels.csv'))
    if has_db:
        map_iptv(chans, a.db)
    else:
        for c in chans: c['iptv'] = None
    if a.grab_list:
        base = json.load(open(a.base, encoding='utf-8')) if os.path.exists(a.base) else []
        have = {i for c in base for i in c.get('ids', [c['id']])}
        extra = {}
        for c in chans:
            if c['iptv'] and c['iptv'] not in have:
                extra[c['iptv']] = {'id': c['iptv'], 'name': c['name'], 'country': c['cc'] or 'RU', 'group': 'only4'}
        json.dump(base + list(extra.values()), open(a.grab_list, 'w', encoding='utf-8'), ensure_ascii=False)
        print(f'Для граббера: свае {len(base)} + only4 {len(extra)}')
        return
    want_ids = {c['tvg'].lower() for c in chans if not is_noepg(c['tvg'])}
    want_keys = set().union(*(c['keys'] for c in chans))
    report = {'generated': NOW.isoformat(), 'sources': {}, 'channels': [], 'problems': []}

    # --- крыніцы
    sources = []   # (назва, {cid: info}, is_provider)
    def add(label, path, default_cc, provider=False):
        try:
            d = read_source(path, want_ids if provider else set(), want_keys, default_cc, keep_single=provider)
            last = max((p[1] for c in d.values() for p in c['progs']), default=None)
            report.setdefault('horizon', {})[label] = last.strftime('%Y-%m-%d %H:%M') if last else None
            sources.append((label, d, provider))
            report['sources'][label] = len(d)
            print(f'{label}: каналаў з праграмай {len(d)}')
        except Exception as ex:
            report['sources'][label] = f'памылка: {type(ex).__name__}'
            print(f'{label}: памылка {ex}', file=sys.stderr)

    fn = os.path.join(a.cache, 'provider.xml')
    try:
        if os.path.exists(a.provider):
            import shutil; shutil.copy(a.provider, fn)
        else:
            download(a.provider, fn)
        add('правайдар', fn, set(), provider=True)
    except Exception as ex:
        report['sources']['правайдар'] = f'недаступны: {type(ex).__name__}'
        print('EPG правайдара недаступны:', ex, file=sys.stderr)
    if os.path.exists(fn): os.remove(fn)
    if os.path.exists(a.own_epg):
        add('наш epg.xml.gz', a.own_epg, set())
    want_iptv = {c['iptv'].lower() for c in chans if c['iptv']}
    for g in sorted(glob.glob(a.guides)):
        try:
            d = read_source(g, want_iptv, want_keys, set())
            if d:
                sources.append(('граббер ' + os.path.basename(g)[:-4], d, False))
                report['sources']['граббер'] = report['sources'].get('граббер', 0) + len(d)
        except Exception as ex:
            print('файл граббера сапсаваны:', g, ex, file=sys.stderr)
    for i, (url, ccs) in enumerate([] if a.no_alt else ALT_SOURCES):
        fn = os.path.join(a.cache, f'alt{i}.xml.gz')
        label = url.split('/')[2].replace('epgshare01.online', 'epgshare01') + ' ' + url.rsplit('/', 1)[1].replace('epg_ripper_', '').replace('.xml.gz', '')
        try:
            download(url, fn); add(label, fn, ccs)
        except Exception as ex:
            report['sources'][label] = f'недаступны: {type(ex).__name__}'
            print(f'{label}: недаступны {ex}', file=sys.stderr)
        if os.path.exists(fn): os.remove(fn)
    prev = None
    if os.path.exists(a.prev):
        try:
            prev = read_source(a.prev, set(), want_keys, set())
            # мінулы выпуск: id каналаў — tvg-id або назва
            report['sources']['мінулы выпуск'] = len(prev)
        except Exception as ex:
            print('мінулы выпуск сапсаваны:', ex, file=sys.stderr)
    prev_by_id = {}
    if prev:
        for cid, c in prev.items():
            prev_by_id[cid] = c['progs']

    provider = next((d for l, d, p in sources if p), {})
    prov_by_id = {cid.lower(): c for cid, c in provider.items()}
    # індэкс па назвах: ключ -> [(крыніца, cid, info)]
    by_key = defaultdict(list)
    by_iptv = defaultdict(list)
    for label, d, is_prov in sources:
        for cid, c in d.items():
            for k in c['keys']:
                by_key[k].append((label, cid, c, is_prov))
            if not is_prov:
                by_iptv[cid.lower().split('@')[0]].append((label, cid, c, is_prov))

    # --- адзін tvg-id на розныя каналы (напр. Discovery CEE і нямецкі Discovery):
    # такі id у EPG не пішам, кожны канал атрымлівае праграму пад сваёй назвай
    by_tvg = defaultdict(list)
    for c in chans:
        if not is_noepg(c['tvg']): by_tvg[c['tvg'].lower()].append(c)
    split_ids = set()
    for i, lst in by_tvg.items():
        variants = {(c['cc'], re.sub(r'(plus\d|hdr|50fps51)$', '', canon(clean_name(c['name'])))) for c in lst}
        if len(variants) > 1:
            split_ids.add(i)
            report['problems'].append({'type': 'shared_id', 'tvg_id': lst[0]['tvg'], 'channels': [c['name'] for c in lst]})

    # --- індэкс назваў перадач па краінах — каб праверыць час правайдара па іншых каналах
    title_idx = defaultdict(lambda: defaultdict(list))
    for label, d, is_prov in sources:
        if is_prov: continue
        for cid, info in d.items():
            for cc in info['cc']:
                for p in info['progs']:
                    if NOW - timedelta(days=1) <= p[0] <= NOW + timedelta(days=3):
                        k = tnorm(p[2])
                        if len(k) >= 6: title_idx[cc][k].append(p[0])

    def twin_shift(P, cc):
        """Зрух часу праграмы правайдара, вызначаны па тых жа перадачах на іншых каналах той краіны."""
        ccs = CC_EQUIV.get(cc, {cc})
        votes, found = Counter(), 0
        for p in P:
            if not (NOW - timedelta(days=1) <= p[0] <= NOW + timedelta(days=2)): continue
            k = tnorm(p[2])
            if len(k) < 6: continue
            lst = [s for x in ccs for s in title_idx.get(x, {}).get(k, [])]
            if not lst or len(lst) > 8: continue
            found += 1
            hs = set()
            for s in lst:
                d = (s - p[0]).total_seconds() / 3600
                r = round(d)
                if abs(d - r) <= 0.17 and -4 <= r <= 4: hs.add(r)
            for h in hs: votes[h] += 1
        if found < 4 or not votes: return None
        h, v = votes.most_common(1)[0]
        if h != 0 and v >= 4 and v >= 0.6 * found and votes.get(0, 0) <= 0.2 * found:
            return h
        return None

    def cyr_share(P):
        t = [p[2] for p in P[:300] if p[2]]
        return sum(1 for x in t if re.search('[а-яА-ЯёЁ]', x)) / len(t) if t else 0

    # каму з каналаў з агульным id належыць праграма правайдара: калі яна руская — рускай версіі,
    # інакш таму, чыя назва супадае з назвай у EPG правайдара
    split_owner = {}
    for i in split_ids:
        pinfo = prov_by_id.get(i, {})
        pk = pinfo.get('keys', set())
        lst = by_tvg[i]
        if cyr_share(pinfo.get('progs', [])) > 0.5:
            lst = [c for c in lst if not c['cc'] or c['cc'] in CYR_CC] or lst
        own = [c for c in lst if c['keys'] & pk] or [c for c in lst if not c['cc']] or lst[:1]
        split_owner[i] = set().union(*(c['keys'] for c in own))

    # --- па каналах
    out_ch = {}     # id у выніковым файле -> {'names': [...], 'progs': [...]}
    for c in chans:
        split = not is_noepg(c['tvg']) and c['tvg'].lower() in split_ids
        cid_out = c['name'] if (is_noepg(c['tvg']) or split) else c['tvg']
        if cid_out in out_ch:
            if c['name'] not in out_ch[cid_out]['names']:
                out_ch[cid_out]['names'].append(c['name'])
            continue
        abroad = bool(c['cc']) and c['cc'] not in RU_LIKE       # замежны канал (польскі, нямецкі...)
        P = prov_by_id.get(c['tvg'].lower(), {}).get('progs', []) if not is_noepg(c['tvg']) else []
        if split and P and not (c['keys'] & split_owner.get(c['tvg'].lower(), set())):
            P = []        # агульны id: праграма правайдара — толькі таму каналу, чыя назва ў правайдара
        if P and abroad and c['cc'] not in CYR_CC and cyr_share(P) > 0.5:
            report['problems'].append({'type': 'wrong_lang', 'channel': c['name'], 'group': c['group'],
                                       'samples': [p[2][:50] for p in P if p[0] >= NOW][:2]})
            P = []                                             # у правайдара тут руская праграма
        # кандыдаты па назве
        cands, foreign = {}, {}
        for k in c['keys']:
            for label, scid, info, is_prov in by_key.get(k, []):
                if is_prov and P: continue
                (cands if cc_ok(info['cc'], c['cc']) else foreign)[(label, scid)] = info
        if c['iptv']:
            for label, scid, info, is_prov in by_iptv.get(c['iptv'].lower(), []):
                cands[(label, scid)] = info
        if not c['cc'] and not P and not cands and foreign:
            cands, foreign = foreign, {}     # міжнародны канал без краіны (Tennis Channel, Go3 Films...) — бяром любую
        def score(item):
            (label, scid), info = item
            ahead = sum(1 for p in info['progs'] if NOW <= p[0] <= NOW + timedelta(days=2))
            # для замежных каналаў крыніцы той краіны лепшыя за наш зводны EPG і рускія агрэгатары
            weak = abroad and (label.startswith('наш epg') or 'iptvx' in label)
            return (0 if weak else 1, min(ahead, 20), ahead, len(info['progs']))
        ranked = sorted(cands.items(), key=score, reverse=True)
        natives = [(k, i) for k, i in ranked if k[0] != 'правайдар' and score((k, i))[2] >= 3]
        alt_nonprov = (natives[0][0][0], natives[0][1]['progs']) if natives else (None, [])

        # --- праверка праграмы правайдара супраць іншай крыніцы
        day = [p[2] for p in P if NOW - timedelta(days=1) <= p[0] <= NOW + timedelta(days=1)]
        looped = len(day) >= 6 and len(set(map(tnorm, day))) / len(day) < 0.6   # фільмы ідуць па крузе
        fixed, prov_ok = 0, True
        if P and alt_nonprov[1] and not looped:
            r = compare(P, alt_nonprov[1])
            if r:
                best, rb, r0, n, other = r
                if best != 0 and rb >= 0.5 and r0 < 0.3:
                    sure = rb >= 0.6 and other <= 0.25 and abroad
                    report['problems'].append({'type': 'time_shift', 'channel': c['name'], 'group': c['group'],
                        'hours': best, 'vs': alt_nonprov[0], 'match': round(rb, 2), 'fixed': bool(FIX_SHIFT and sure),
                        'samples': samples(P, alt_nonprov[1])})
                    if FIX_SHIFT and sure:
                        P, fixed = shift_progs(P, best), best
                    else:
                        prov_ok = False
                elif rb < 0.15:
                    report['problems'].append({'type': 'mismatch', 'channel': c['name'], 'group': c['group'],
                        'vs': alt_nonprov[0], 'match': round(rb, 2), 'samples': samples(P, alt_nonprov[1])})
                    if abroad: prov_ok = False
        elif P and abroad and not natives and not looped:
            h = twin_shift(P, c['cc'])
            if h:
                report['problems'].append({'type': 'time_shift', 'channel': c['name'], 'group': c['group'],
                    'hours': h, 'vs': 'тых жа перадач на іншых каналах', 'match': 1, 'fixed': bool(FIX_SHIFT),
                    'samples': []})
                if FIX_SHIFT: P, fixed = shift_progs(P, h), h

        def verified(info, trusted, base):
            if not base: return trusted
            if trusted and base[-1][1] <= NOW: return True   # няма праграмы правайдара наперад
            rr = compare(base, info['progs'])
            if rr is None: return trusted
            return rr[2] >= 0.3
        prov_label = f'правайдар (час папраўлены на {fixed:+d} г)' if fixed else 'правайдар'

        def detail(lst):
            t = [len(p[2]) for p in lst if NOW <= p[0] <= NOW + timedelta(days=1)]
            return (sum(t) / len(t), len(t)) if t else (0, 0)
        if abroad and natives:
            # з крыніц, што пакрываюць амаль столькі ж наперад, бяром тую, дзе назвы падрабязнейшыя
            # (sky.com «Motorsport: FIA GT World Cup» супраць epgshare01 «Motorsport»)
            full = [x for x in natives[:4] if score(x)[1] >= 0.8 * score(natives[0])[1]]
            rich = max(full, key=lambda x: detail(x[1]['progs'])[0])
            if detail(rich[1]['progs'])[0] >= 1.3 * detail(natives[0][1]['progs'])[0]:
                natives = [rich] + [x for x in natives if x is not rich]
            # замежны канал: аснова — праграма з крыніц той краіны; правайдар толькі дапаўняе, калі яго час правільны
            base = natives[0][1]['progs']
            final, used = list(base), [natives[0][0][0]]
            for (label, scid), info in natives[1:3]:
                if verified(info, True, base):
                    before = len(final); final = fill(final, info['progs'])
                    if len(final) > before: used.append(label)
            if P and prov_ok and (fixed or verified({'progs': P}, False, base)):
                before = len(final); final = fill(final, P)
                if len(final) > before: used.append(prov_label)
        else:
            # крыніцы, якія даў карыстальнік (epg.team, rv77), бяром заўсёды, без праверкі супраць правайдара
            mine = [(k, i) for k, i in ranked if any(m in k[0] for m in MY_SOURCES) and score((k, i))[2] >= 1]
            pool = mine + [(k, i) for k, i in ranked if (k, i) not in mine and verified(i, True, P)]
            pool += sorted([(k, i) for k, i in foreign.items() if P and verified(i, False, P)], key=score, reverse=True)
            final, used = list(P), ([prov_label] if P else [])
            if mine and (not P or P[-1][1] < NOW + timedelta(hours=24)):
                # у правайдара праграмы наперад мала — аснова з крыніцы карыстальніка
                final, used = fill(list(mine[0][1]['progs']), P), [mine[0][0][0]] + ([prov_label] if P else [])
                pool = [x for x in pool if x is not mine[0]]
            # больш падрабязная праграма з тым жа часам (напр. Okko у epg.team) — бярэм яе за аснову
            if P and pool:
                pd, pn = detail(P)
                rich = max(pool, key=lambda x: detail(x[1]['progs'])[0])
                rd, rn = detail(rich[1]['progs'])
                if pn and rd >= 1.3 * pd and rn >= 0.8 * pn:
                    final, used = fill(list(rich[1]['progs']), P), [rich[0][0] + ' (падрабязней)', prov_label]
                    pool = [x for x in pool if x is not rich]
            for (label, scid), info in pool[:3]:
                before = len(final)
                final = fill(final, info['progs'])
                if len(final) > before: used.append(label)
        pv = prev_by_id.get(cid_out, [])
        if pv:
            before = len(final)
            final = fill(final, [p for p in pv if p[1] <= NOW])
            if len(final) > before: used.append('мінулы выпуск')
        out_ch[cid_out] = {'names': [c['name']], 'progs': final, 'cc': c['cc'],
                           'chan': c['group'] + ' ' + c['name']}

        ahead = [p for p in final if p[1] > NOW]
        last = max((p[1] for p in final), default=None)
        info = {'name': c['name'], 'group': c['group'], 'tvg_id': c['tvg'], 'sources': used,
                'programmes': len(final),
                'until': last.strftime('%Y-%m-%d %H:%M') if last else None}
        report['channels'].append(info)

        if not ahead:
            pool_keys = [k for k, lst in by_key.items() if any(cc_ok(i['cc'], c['cc']) for _, _, i, _ in lst)]
            near = []
            for k in c['keys']:
                for m in difflib.get_close_matches(k, pool_keys, n=2, cutoff=0.75):
                    near += [i['names'][0] for _, _, i, _ in by_key[m][:1]]
            report['problems'].append({'type': 'no_epg', 'channel': c['name'], 'group': c['group'],
                                       'near': list(dict.fromkeys(near))[:3]})
        else:
            gaps, overl = 0, 0
            nxt = sorted(p for p in final if NOW <= p[0] <= NOW + timedelta(days=1))
            for x, y in zip(nxt, nxt[1:]):
                if y[0] - x[1] > timedelta(hours=2): gaps += 1
                if x[1] - y[0] > timedelta(minutes=5): overl += 1
            if gaps or overl:
                report['problems'].append({'type': 'gaps', 'channel': c['name'], 'group': c['group'],
                                           'gaps': gaps, 'overlaps': overl})

    # --- каналы «+2/+4/+7» супраць асноўнага
    for c in chans:
        m = re.match(r'(.+)-pl(\d)$', c['tvg'])
        if not m: continue
        base, h = m.group(1), int(m.group(2))
        P = prov_by_id.get(c['tvg'].lower(), {}).get('progs', [])
        B = prov_by_id.get(base.lower(), {}).get('progs', [])
        if P and B:
            r = compare(B, P)
            if r and r[0] != -h and r[1] >= 0.5:
                report['problems'].append({'type': 'timeshift_channel', 'channel': c['name'],
                                           'expected_hours': -h, 'found_hours': r[0]})

    # --- патокі, пераблытаныя ў правайдара: мяняем праграмы месцамі
    for na, nb in STREAM_SWAPS:
        ka = next((k for k, d in out_ch.items() if na in d['names']), None)
        kb = next((k for k, d in out_ch.items() if nb in d['names']), None)
        if ka and kb and ka != kb:
            out_ch[ka]['progs'], out_ch[kb]['progs'] = out_ch[kb]['progs'], out_ch[ka]['progs']
            out_ch[ka]['src'], out_ch[kb]['src'] = nb, na
            print(f'праграмы памяняны месцамі: {na} <-> {nb}')

    # --- запіс
    with gzip.open(a.out, 'wt', encoding='utf-8') as out:
        out.write('<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="aleksania1/tv only4">\n')
        real = {n for d in out_ch.values() for n in d['names']}
        for cid, d in out_ch.items():
            names = list(dict.fromkeys(d['names'] + [TAG_RE.sub(' ', n).strip() for n in d['names']] +
                                       [clean_name(n) for n in d['names']]))   # Навігатар шукае назву без «[IT]»
            names = [n for n in names if n in d['names'] or n not in real]   # «Sky Sports Mix HD» (DE) і «Sky Sports Mix HD [UK]» — розныя каналы
            dn = ''.join(f'<display-name>{esc(n)}</display-name>' for n in names)
            out.write(f'<channel id="{esc(cid)}">{dn}</channel>\n')
        day0 = NOW.replace(minute=0, second=0, microsecond=0) - timedelta(days=1)
        tl = {} if a.no_alt else teleman_live({cid: d.get('src', d['names'][0]) for cid, d in out_ch.items() if d.get('cc') == 'PL'})
        report['sources']['teleman.pl (прамыя эфіры)'] = sum(len(v) for v in tl.values())
        def is_live(cid, d, p):
            return mark_live(p[3], p[2], d.get('chan', '')) or (cid in tl and not p[2].startswith(('⋗', '>')) and near_any(p[0], tl[cid]))
        # нямецкі Eurosport не піша «Live» — бяром знак з іншых версій, калі супадаюць пачатак і від спорту
        euro = {cid: d for cid, d in out_ch.items() if 'eurosport' in canon(d['names'][0])}
        euro_live = defaultdict(list)
        for cid, d in euro.items():
            if d.get('cc') == 'DE': continue
            for p in d['progs']:
                if sport_of(p[2]) is not None and (p[2].startswith('⋗') or is_live(cid, d, p)):
                    euro_live[sport_of(p[2])].append(p[0])
        for cid, d in out_ch.items():
            attr = f' channel="{esc(cid)}"'
            if not any(p[1] > NOW for p in d['progs']):
                st = max([day0] + [p[1] for p in d['progs']])
                while st < HI:
                    out.write(f'<programme{attr} start="{ftime(st)}" stop="{ftime(st + timedelta(hours=2))}">'
                              f'<title>{NO_EPG_TITLE}</title></programme>\n')
                    st += timedelta(hours=2)
            for p in d['progs']:
                x = p[3]
                if is_live(cid, d, p) or (cid in euro and d.get('cc') == 'DE' and not p[2].startswith('⋗')
                                          and near_any(p[0], euro_live.get(sport_of(p[2]), []))):
                    x = re.sub(r'(<title[^>]*>)\s*', r'\1' + LIVE_MARK, x, count=1)
                out.write(x.replace('<programme', '<programme' + attr, 1).strip() + '\n')
        out.write('</tv>\n')

    # --- справаздача
    by_grp = defaultdict(lambda: [0, 0, 0])
    for ch in report['channels']:
        g = by_grp[ch['group']]; g[0] += 1
        if ch['until'] and ch['until'] > NOW.strftime('%Y-%m-%d %H:%M'): g[1] += 1
        if ch['until'] and ch['until'] >= (NOW + timedelta(days=2)).strftime('%Y-%m-%d %H:%M'): g[2] += 1
    report['by_group'] = {g: {'channels': v[0], 'with_epg': v[1], 'two_days': v[2]} for g, v in by_grp.items()}
    json.dump(report, open(a.report + '.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    L = [f'EPG для only4 — {NOW:%Y-%m-%d %H:%M} UTC', '',
         'Крыніцы (колькасць каналаў з праграмай):']
    L += [f'  {k}: {v}' + (f' (праграма да {report["horizon"][k]} UTC)' if report.get('horizon', {}).get(k) else '')
          for k, v in report['sources'].items()]
    L += ['', 'Па групах: каналаў / з праграмай / з праграмай на 2+ дні']
    L += [f'  {g}: {v["channels"]} / {v["with_epg"]} / {v["two_days"]}' for g, v in report['by_group'].items()]
    T = {'time_shift': 'Праграма правайдара зрушаная ў часе', 'mismatch': 'Праграма правайдара не супадае з іншай крыніцай (магчыма, чужы канал, іншая версія канала або іншая мова; іншую крыніцу тады не бяру)',
         'shared_id': 'Адзін tvg-id на розныя каналы — у EPG яны падпісаны назвамі, кожны са сваёй праграмай',
         'wrong_lang': 'Замежны канал, а ў правайдара на ім руская праграма — бяру праграму той краіны',
         'timeshift_channel': 'Канал «+N»: зрух не адпавядае назве', 'no_epg': 'Праграмы няма нідзе',
         'gaps': 'Дзіркі (больш за 2 г) або накладкі ў бліжэйшыя суткі'}
    for t, title in T.items():
        items = [p for p in report['problems'] if p['type'] == t]
        if not items: continue
        L += ['', f'{title}: {len(items)}']
        for p in items:
            if t == 'time_shift':
                L.append(f'  {p["channel"]}: у правайдара на {abs(p["hours"])} г ' +
                         ('раней' if p['hours'] > 0 else 'пазней') + f', чым паводле {p["vs"]}' +
                         (' — ПАПРАЎЛЕНА' if p.get('fixed') else ' — не папраўляю, няпэўна') + ' (правайдар / іншая):')
                L += [f'      {s}' for s in p['samples']]
            elif t == 'mismatch':
                L.append(f'  {p["channel"]} (супраць {p["vs"]}):')
                L += [f'      {s}' for s in p['samples']]
            elif t == 'shared_id':
                L.append(f'  {p["tvg_id"]}: ' + '; '.join(p['channels']))
            elif t == 'timeshift_channel':
                L.append(f'  {p["channel"]}: чакаўся {p["expected_hours"]:+d} г, у EPG {p["found_hours"]:+d} г')
            elif t == 'gaps':
                L.append(f'  {p["channel"]}: дзірак {p["gaps"]}, накладак {p["overlaps"]}')
            elif t == 'wrong_lang':
                L.append(f'  {p["channel"]}: ' + ' / '.join(p['samples']))
            else:
                L.append(f'  {p["group"]}: {p["channel"]}' + (f'  (падобныя: {"; ".join(p["near"])})' if p.get('near') else ''))
    open(a.report + '.txt', 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    print('\n'.join(L[:40]))

if __name__ == '__main__':
    main()
