#!/usr/bin/env python3
"""Уласны EPG для плэйліста.

1) prepare: па спісе каналаў (channels.json) выбірае з iptv-org/epg сайты,
   з якіх можна сабраць праграму, і піша custom.channels.xml для граббера.
2) merge: зводзіць у адзін epg.xml.gz
   - праграму, сабраную грабберам iptv-org/epg (па tvg-id, самае дакладнае),
   - гатовыя XMLTV-файлы (па назве канала) для астатніх,
   - запаўняльнік з назвай канала для тых, чыёй праграмы няма нідзе.
"""
import argparse, glob, gzip, json, os, re, sys, urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------- НАЛАДЫ
XMLTV_SOURCES = [           # (URL, краіны, якім аддаецца перавага)
    ('https://iptvx.one/epg/epg_noarch.xml.gz', {'RU', 'BY', 'UA'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_PL1.xml.gz', {'PL'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz', {'DE', 'AT'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_IT1.xml.gz', {'IT', 'VA', 'SM'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz', {'UK', 'GB'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_US_SPORTS1.xml.gz', {'US'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz', {'US'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_RAKUTEN_IT1.xml.gz', {'IT'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_RAKUTEN_DE1.xml.gz', {'DE', 'AT'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_RAKUTEN_PL1.xml.gz', {'PL'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_PLEX1.xml.gz', set()),
    ('https://epgshare01.online/epgshare01/epg_ripper_DISTROTV1.xml.gz', set()),
]
SITES_PER_CHANNEL = 2       # колькі сайтаў спрабаваць для аднаго канала (запасны варыянт)
DAYS_BACK_HOURS = 6
DAYS_AHEAD = 3
FILLER = True               # запаўняльнік для каналаў без праграмы
FILLER_BLOCK_HOURS = 2
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36'
TLD = {'RU': ('.ru',), 'BY': ('.by',), 'UA': ('.ua',), 'PL': ('.pl',), 'DE': ('.de',),
       'AT': ('.at', '.de'), 'IT': ('.it',), 'VA': ('.it', '.va'), 'SM': ('.it', '.sm'),
       'US': ('.com',), 'UK': ('.uk', '.co.uk'), 'GB': ('.uk',)}
# ----------------------------------------------------------------------

def norm(s):
    s = (s or '').lower().replace('ё', 'е')
    s = re.sub(r'\b(hd|fhd|uhd|sd|4k|hevc|orig|tv|тв|channel|канал|\+\d)\b', ' ', s)
    return re.sub(r'[\W_]+', '', s)

def esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')

def working_sites(epg_repo):
    ok = set()
    for m in re.finditer(r'<a href="sites/([^"]+)">[^<]*</a></td><td[^>]*>\d*</td><td[^>]*>(\S+)</td>',
                         open(os.path.join(epg_repo, 'SITES.md'), encoding='utf-8').read()):
        if '🟢' in m.group(2):
            ok.add(m.group(1))
    return ok

# ---------------------------------------------------------------- prepare
def prepare(a):
    chans = json.load(open(a.channels, encoding='utf-8'))
    want = {c['id']: c for c in chans}
    ok = working_sites(a.epg_repo)
    found = defaultdict(list)       # наш id -> [(rank, site, радок <channel>)]
    for f in glob.glob(os.path.join(a.epg_repo, 'sites', '*', '*.channels.xml')):
        site = os.path.basename(os.path.dirname(f))
        if site not in ok:
            continue
        for line in open(f, encoding='utf-8', errors='ignore'):
            m = re.search(r'<channel\b[^>]*xmltv_id="([^"]+)"[^>]*>.*?</channel>', line)
            if not m:
                continue
            base = m.group(1).split('@')[0]
            if base in want:
                c = want[base]
                rank = 0 if site.endswith(TLD.get(c['country'], ('#',))) else 1
                found[base].append((rank, site, m.group(0)))
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<channels>']
    n = 0
    for cid, lst in found.items():
        lst.sort(key=lambda t: (t[0], t[1]))
        seen = set()
        for rank, site, line in lst:
            if site in seen:
                continue
            seen.add(site)
            out.append('  ' + line)
            n += 1
            if len(seen) >= SITES_PER_CHANNEL:
                break
    out.append('</channels>')
    open(a.out, 'w', encoding='utf-8').write('\n'.join(out) + '\n')
    print(f'Каналаў плэйліста: {len(chans)}; граббер збярэ для {len(found)} (радкоў: {n})')

# ---------------------------------------------------------------- merge
def iter_xml(path):
    op = gzip.open if path.endswith('.gz') else open
    with op(path, 'rb') as fh:
        for _, el in ET.iterparse(fh, events=('end',)):
            if el.tag in ('channel', 'programme'):
                yield el
                el.clear()

def download(url, fn):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=300) as r, open(fn, 'wb') as fh:
        while True:
            b = r.read(1 << 20)
            if not b: break
            fh.write(b)

def merge(a):
    chans = json.load(open(a.channels, encoding='utf-8'))
    by_id = {c['id']: c for c in chans}
    now = datetime.now(timezone.utc)
    lo = (now - timedelta(hours=DAYS_BACK_HOURS)).strftime('%Y%m%d%H%M%S')
    hi = (now + timedelta(days=DAYS_AHEAD)).strftime('%Y%m%d%H%M%S')
    progs = defaultdict(dict)       # наш id -> {крыніца: [xml-радкі]}
    def take(el, our, src):
        st = el.get('start', '')[:14]
        if lo <= st <= hi:
            el.set('channel', our)
            progs[our].setdefault(src, []).append(ET.tostring(el, encoding='unicode'))
    # 1. граббер iptv-org/epg — супастаўленне па tvg-id
    for g in a.grabbed:
        if not os.path.exists(g):
            print('няма файла граббера:', g, file=sys.stderr); continue
        try:
            for el in iter_xml(g):
                if el.tag == 'programme':
                    base = (el.get('channel') or '').split('@')[0]
                    if base in by_id:
                        take(el, base, 'grab:' + (el.get('site') or g))
        except ET.ParseError as ex:
            print('файл граббера сапсаваны:', g, ex, file=sys.stderr)
    # 2. гатовыя XMLTV — па назве, толькі для каналаў, дзе граббер нічога не даў
    need = {c['id'] for c in chans if c['id'] not in progs}
    names = defaultdict(set)
    for c in chans:
        if c['id'] in need:
            for n in [c['name']] + (c.get('alt') or []):
                if norm(n): names[norm(n)].add(c['id'])
    os.makedirs(a.cache, exist_ok=True)
    for i, (url, countries) in enumerate(XMLTV_SOURCES):
        fn = os.path.join(a.cache, f'src{i}.xml.gz')
        try:
            download(url, fn)
        except Exception as ex:
            print('EPG недаступны:', url, ex, file=sys.stderr); continue
        mapping = {}
        try:
            for el in iter_xml(fn):
                if el.tag == 'channel':
                    for dn in el.findall('display-name'):
                        for our in names.get(norm(dn.text), ()):
                            # перавага крыніцы сваёй краіны
                            if our not in mapping.values() or by_id[our]['country'] in countries:
                                mapping[el.get('id')] = our
                elif el.tag == 'programme':
                    our = mapping.get(el.get('channel'))
                    if our and our in need:
                        take(el, our, f'xmltv{i}')
        except Exception as ex:
            print('EPG сапсаваны:', url, ex, file=sys.stderr)
        os.remove(fn)
    # 3. запіс: для кожнага канала адна крыніца — з найбольшай колькасцю перадач
    real, filler = 0, 0
    with gzip.open(a.out, 'wt', encoding='utf-8') as out:
        out.write('<?xml version="1.0" encoding="UTF-8"?>\n<tv generator-info-name="aleksania1/tv">\n')
        for c in chans:
            out.write(f'<channel id="{esc(c["id"])}"><display-name>{esc(c["name"])}</display-name></channel>\n')
        for c in chans:
            srcs = progs.get(c['id'])
            if srcs:
                best = max(srcs.values(), key=len)
                out.write('\n'.join(best) + '\n'); real += 1
            elif FILLER:
                t = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=now.hour % FILLER_BLOCK_HOURS)
                t -= timedelta(hours=DAYS_BACK_HOURS)
                end = now + timedelta(days=DAYS_AHEAD)
                while t < end:
                    t2 = t + timedelta(hours=FILLER_BLOCK_HOURS)
                    out.write(f'<programme start="{t:%Y%m%d%H%M%S} +0000" stop="{t2:%Y%m%d%H%M%S} +0000" '
                              f'channel="{esc(c["id"])}"><title>{esc(c["name"])}</title></programme>\n')
                    t = t2
                filler += 1
        out.write('</tv>\n')
    print(f'EPG: з праграмай {real} з {len(chans)}, запаўняльнік {filler}')
    if a.stats and os.path.exists(a.stats):
        st = json.load(open(a.stats, encoding='utf-8'))
        st['with_epg'] = real; st['epg_filler'] = filler
        by_grp = defaultdict(lambda: [0, 0])
        for c in chans:
            by_grp[c['group']][1] += 1
            if c['id'] in progs: by_grp[c['group']][0] += 1
        st['epg_by_group'] = {g: f'{v[0]}/{v[1]}' for g, v in by_grp.items()}
        json.dump(st, open(a.stats, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest='cmd', required=True)
    p = sp.add_parser('prepare'); p.add_argument('--channels', required=True)
    p.add_argument('--epg-repo', required=True); p.add_argument('--out', required=True)
    m = sp.add_parser('merge'); m.add_argument('--channels', required=True)
    m.add_argument('--grabbed', nargs='*', default=[]); m.add_argument('--out', required=True)
    m.add_argument('--stats', default=''); m.add_argument('--cache', default='epg-cache')
    a = ap.parse_args()
    prepare(a) if a.cmd == 'prepare' else merge(a)

if __name__ == '__main__':
    main()
