#!/usr/bin/env python3
"""Збірка плэйліста IPTV з EPG па групах. Запускаецца штодня праз GitHub Actions."""
import argparse, asyncio, csv, glob, gzip, json, os, re, sys, time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

# ---------------------------------------------------------------- НАЛАДЫ
COUNTRY_GROUPS = {          # краіна -> група
    'RU': 'Российские', 'BY': 'Белорусские', 'UA': 'Украинские',
    'PL': 'Польские', 'DE': 'Немецкие', 'AT': 'Немецкие',
    'IT': 'Итальянские', 'VA': 'Итальянские', 'SM': 'Итальянские',
}
SPORT_EXTRA_COUNTRIES = {'US', 'UK', 'GB', 'INT'}   # спорт бярэм і адсюль
THEMES = [                  # (група, катэгорыі iptv-org), парадак = прыярытэт
    ('Эротика 18+', {'xxx'}),
    ('Спорт', {'sports'}),
    ('Кино', {'movies'}),
    ('Сериалы', {'series'}),
    ('Музыка', {'music'}),
    ('Познавательные', {'documentary', 'education', 'science', 'travel', 'outdoor', 'culture'}),
]
GROUP_ORDER = ['Российские', 'Спорт', 'Познавательные', 'Кино', 'Сериалы', 'Музыка',
               'Белорусские', 'Украинские', 'Польские', 'Немецкие', 'Итальянские', 'Эротика 18+']
# Платныя каналы: у адкрытых зборках яны трапляюцца толькі як чужыя
# ретрансляцыі, таму іх не бярэм (акрамя афіцыйных FAST-платформаў).
PAID_BRANDS = re.compile(
    r'okko|окко|setanta|матч!|match!|матч премьер|match premier|eurosport|евроспорт|'
    r'espn|fox sports|bein|sky sport|dazn|eleven sports|polsat sport|canal\+ sport|'
    r'viaplay|viasat sport|premier league tv|playboy|brazzers|hustler|private tv|'
    r'dorcel|redlight|penthouse|vivid|viju|megogo|кинопоиск|kinopoisk|amedia|start triumf|'
    r'canal\+|nba tv|nfl network|nhl network|golf channel|boks tv|бокс тв|khl prime', re.I)
OFFICIAL_HOSTS = re.compile(r'pluto\.tv|samsung|plex\.tv|rakuten|roku|amagi|wurl|'
                            r'xumo|distro\.tv|tubi|stirr|sportstribal', re.I)
EPG_SOURCES = [             # (URL, краіны, якім аддаецца перавага)
    ('https://iptvx.one/epg/epg_noarch.xml.gz', {'RU', 'BY', 'UA'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_PL1.xml.gz', {'PL'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz', {'DE', 'AT'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_IT1.xml.gz', {'IT', 'VA', 'SM'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz', {'UK', 'GB'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_US_SPORTS1.xml.gz', {'US'}),
    ('https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz', {'US'}),
]
FREE_CHANNEL_IDS = {'Match.ru'}  # федэральны «Матч ТВ» бясплатны, яго пакідаем
FREE_TV_URL = 'https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8'
MAX_FAILS = 3               # колькі дзён запар паток можа не адказваць
EPG_DAYS = 3
# ----------------------------------------------------------------------

def parse_m3u(text):
    out, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        l = lines[i].strip()
        if l.startswith('#EXTINF'):
            opts, j = [], i + 1
            while j < len(lines) and (lines[j].startswith('#') or not lines[j].strip()):
                if lines[j].startswith(('#EXTVLCOPT', '#KODIPROP')):
                    opts.append(lines[j].strip())
                j += 1
            if j < len(lines) and lines[j].strip().startswith('http'):
                attrs, _, name = l.partition(',')
                a = dict(re.findall(r'([\w-]+)="([^"]*)"', attrs))
                out.append({'attrs': a, 'name': name.strip(), 'opts': opts, 'url': lines[j].strip()})
            i = j + 1
        else:
            i += 1
    return out

def quality(name):
    m = re.search(r'\((\d{3,4})[pi]\)', name)
    return int(m.group(1)) if m else 0

def clean_name(name):
    name = re.sub(r'\s*\(\d{3,4}[pi]\)|\s*\[[^\]]*\]|\s*[ⓈⓉⒼⓎ]', '', name)
    return re.sub(r'\s+', ' ', name).strip()

def norm(s):
    s = s.lower().replace('ё', 'е')
    s = re.sub(r'\b(hd|fhd|uhd|sd|4k|hevc|orig|\+\d)\b', ' ', s)
    return re.sub(r'[\W_]+', '', s)

def load_db(db):
    ch = {r['id']: r for r in csv.DictReader(open(f'{db}/channels.csv', encoding='utf-8'))}
    logos = {}
    for r in csv.DictReader(open(f'{db}/logos.csv', encoding='utf-8')):
        if r['channel'] not in logos or not r['feed']:
            logos[r['channel']] = r['url']
    return ch, logos

def classify(country, cats, nsfw):
    cats = set(filter(None, cats.split(';'))) | ({'xxx'} if nsfw else set())
    for grp, need in THEMES:
        if cats & need:
            if grp == 'Спорт' and (country in COUNTRY_GROUPS or country in SPORT_EXTRA_COUNTRIES):
                return grp
            if grp != 'Спорт' and country in COUNTRY_GROUPS:
                return grp
    return COUNTRY_GROUPS.get(country)

def collect(iptv_dir, free_tv_text, db):
    ch, logos = load_db(db)
    cands = {}
    sources = [(f, open(f, encoding='utf-8', errors='ignore').read()) for f in sorted(glob.glob(f'{iptv_dir}/*.m3u'))]
    sources.append(('free-tv', free_tv_text))
    for fname, text in sources:
        fcountry = os.path.basename(fname).split('_')[0].split('.')[0].upper()
        for e in parse_m3u(text):
            url = e['url']
            if 'twitch.tv' in url or 'youtube.com' in url:
                continue
            tid = e['attrs'].get('tvg-id', '').split('@')[0]
            rec = ch.get(tid)
            if rec and rec.get('closed'):
                continue
            country = (rec['country'] if rec else e['attrs'].get('tvg-country', fcountry)).upper()
            name = clean_name(rec['name'] if rec else e['name'])
            if rec and country in ('RU', 'BY', 'UA'):
                cyr = [n for n in rec['alt_names'].split(';') if re.search('[а-яёіўє]', n, re.I)]
                if cyr: name = clean_name(cyr[0])
            if tid not in FREE_CHANNEL_IDS and PAID_BRANDS.search(name) and not OFFICIAL_HOSTS.search(url + fname):
                continue
            grp = classify(country, rec['categories'] if rec else '', rec and rec['is_nsfw'] == 'TRUE')
            if not grp:
                continue
            key = tid or norm(name) + '.' + country.lower()
            c = cands.setdefault(key, {'id': key, 'name': name, 'country': country, 'group': grp,
                                       'logo': logos.get(tid) or e['attrs'].get('tvg-logo', ''),
                                       'alt': (rec['alt_names'].split(';') if rec and rec['alt_names'] else []),
                                       'streams': []})
            if url not in {s['url'] for s in c['streams']}:
                c['streams'].append({'url': url, 'opts': e['opts'], 'q': quality(e['name']),
                                     'not247': 'Not 24/7' in e['name']})
    return list(cands.values())

# ------------------------------------------------------- праверка патокаў
async def check_one(sess, s, sem):
    import aiohttp
    hdr = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36'}
    for o in s['opts']:
        if 'http-user-agent=' in o: hdr['User-Agent'] = o.split('=', 1)[1]
        if 'http-referrer=' in o: hdr['Referer'] = o.split('=', 1)[1]
    async with sem:
        try:
            async with sess.get(s['url'], headers=hdr, allow_redirects=True) as r:
                if r.status in (401, 403, 451):
                    return 'geo'
                if r.status != 200:
                    return 'dead'
                body = (await r.content.read(65536)).decode('utf-8', 'ignore')
                if '.m3u8' in s['url'] or '#EXTM3U' in body:
                    if '#EXTM3U' not in body:
                        return 'dead'
                    sub = [l for l in body.splitlines() if l and not l.startswith('#')]
                    if sub and '#EXT-X-STREAM-INF' in body:
                        async with sess.get(urljoin(str(r.url), sub[0]), headers=hdr) as r2:
                            return 'ok' if r2.status == 200 else ('geo' if r2.status in (401, 403, 451) else 'dead')
                return 'ok'
        except Exception:
            return 'dead'

async def check_all(streams):
    import aiohttp
    sem = asyncio.Semaphore(150)
    tmo = aiohttp.ClientTimeout(total=15, connect=8)
    async with aiohttp.ClientSession(timeout=tmo, connector=aiohttp.TCPConnector(ssl=False, limit=0)) as sess:
        res = await asyncio.gather(*(check_one(sess, s, sem) for s in streams))
    return dict(zip((s['url'] for s in streams), res))

# ------------------------------------------------------------------ EPG
def build_epg(chans, out_path, cache_dir):
    import urllib.request
    idx = {}   # norm name -> [(src_i, epg_id)]
    files = []
    for i, (url, _) in enumerate(EPG_SOURCES):
        fn = os.path.join(cache_dir, f'epg{i}.xml.gz')
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36'})
            with urllib.request.urlopen(req, timeout=180) as r, open(fn, 'wb') as fh:
                fh.write(r.read())
            files.append((i, fn))
        except Exception as ex:
            print('EPG недаступны:', url, ex, file=sys.stderr); continue
        try:
            for _, el in ET.iterparse(gzip.open(fn), events=('end',)):
                if el.tag == 'channel':
                    for dn in el.findall('display-name'):
                        if dn.text: idx.setdefault(norm(dn.text), []).append((i, el.get('id')))
                    el.clear()
                elif el.tag == 'programme':
                    el.clear()
        except Exception as ex:
            print('EPG сапсаваны:', url, ex, file=sys.stderr)
    want = {}  # (src_i, epg_id) -> our id
    matched = 0
    for c in chans:
        hits = []
        for n in [c['name']] + c['alt']:
            hits += idx.get(norm(n), [])
        if not hits: continue
        hits.sort(key=lambda h: 0 if c['country'] in EPG_SOURCES[h[0]][1] else 1)
        want.setdefault(hits[0], c['id']); matched += 1
    now = datetime.now(timezone.utc)
    lo, hi = (now - timedelta(hours=6)).strftime('%Y%m%d%H%M%S'), (now + timedelta(days=EPG_DAYS)).strftime('%Y%m%d%H%M%S')
    with gzip.open(out_path, 'wt', encoding='utf-8') as out:
        out.write('<?xml version="1.0" encoding="UTF-8"?>\n<tv>\n')
        for c in chans:
            out.write(f'<channel id="{esc(c["id"])}"><display-name>{esc(c["name"])}</display-name></channel>\n')
        for i, fn in files:
            try:
                for _, el in ET.iterparse(gzip.open(fn), events=('end',)):
                    if el.tag == 'programme':
                        our = want.get((i, el.get('channel')))
                        if our and lo <= el.get('start', '')[:14] <= hi:
                            el.set('channel', our)
                            out.write(ET.tostring(el, encoding='unicode'))
                        el.clear()
                    elif el.tag == 'channel':
                        el.clear()
            except Exception:
                pass
        out.write('</tv>\n')
    return matched

def esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')

# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--iptv', required=True); ap.add_argument('--db', required=True)
    ap.add_argument('--free-tv', required=True); ap.add_argument('--out', required=True)
    ap.add_argument('--base-url', default=''); ap.add_argument('--state', default='')
    ap.add_argument('--no-check', action='store_true'); ap.add_argument('--no-epg', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    chans = collect(a.iptv, open(a.free_tv, encoding='utf-8', errors='ignore').read(), a.db)
    state = {}
    if a.state and os.path.exists(a.state):
        try: state = json.load(open(a.state))
        except Exception: state = {}
    all_streams = [s for c in chans for s in c['streams']]
    print(f'Каналаў-кандыдатаў: {len(chans)}, патокаў: {len(all_streams)}')
    res = {} if a.no_check else asyncio.run(check_all(all_streams))
    today = time.strftime('%Y-%m-%d')
    new_state, final = {}, []
    for c in chans:
        alive = []
        for s in c['streams']:
            st = dict(state.get(s['url'], {'fails': 0, 'ever_ok': False}))
            r = res.get(s['url'], 'ok')
            if r == 'ok':
                st = {'fails': 0, 'ever_ok': True, 'last_ok': today}
            elif r == 'geo':
                st['fails'] = st.get('fails', 0)   # не лічым памылкай: можа быць гео-абмежаванне
                st['geo'] = True
            else:
                st['fails'] = st.get('fails', 0) + 1
            new_state[s['url']] = st
            usable = (r == 'ok') or (st.get('ever_ok') and st['fails'] < MAX_FAILS) or \
                     (r == 'geo' and c['country'] in COUNTRY_GROUPS)
            if usable:
                alive.append((r == 'ok', not s['not247'], s['q'], s))
        if alive:
            alive.sort(key=lambda t: t[:3], reverse=True)
            c['best'] = alive[0][3]
            final.append(c)
    final.sort(key=lambda c: (GROUP_ORDER.index(c['group']), c['name'].lower()))
    epg_url = f'{a.base_url.rstrip("/")}/epg.xml.gz' if a.base_url else 'epg.xml.gz'
    with open(os.path.join(a.out, 'playlist.m3u'), 'w', encoding='utf-8') as f:
        f.write(f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"\n')
        for c in final:
            f.write(f'#EXTINF:-1 tvg-id="{c["id"]}" tvg-name="{esc(c["name"])}" tvg-logo="{c["logo"]}" '
                    f'group-title="{c["group"]}",{c["name"]}\n')
            for o in c['best']['opts']: f.write(o + '\n')
            f.write(c['best']['url'] + '\n')
    json.dump(new_state, open(os.path.join(a.out, 'state.json'), 'w'))
    matched = 0 if a.no_epg else build_epg(final, os.path.join(a.out, 'epg.xml.gz'), a.out + '/../')
    from collections import Counter
    stats = Counter(c['group'] for c in final)
    report = {'updated': datetime.now(timezone.utc).isoformat(timespec='minutes'), 'channels': len(final),
              'with_epg': matched, 'groups': {g: stats.get(g, 0) for g in GROUP_ORDER}}
    json.dump(report, open(os.path.join(a.out, 'stats.json'), 'w'), ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))

if __name__ == '__main__':
    main()
