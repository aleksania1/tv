#!/usr/bin/env python3
"""Збірка плэйліста IPTV з EPG па групах. Запускаецца штодня праз GitHub Actions."""
import argparse, asyncio, csv, glob, gzip, json, os, re, sys, time
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

# ---------------------------------------------------------------- НАЛАДЫ
COUNTRY_GROUPS = {          # краіна -> група
    'RU': 'Российские', 'BY': 'Белорусские', 'UA': 'Украинские',
    'PL': 'Польские', 'DE': 'Немецкие', 'AT': 'Немецкие',
    'IT': 'Итальянские', 'VA': 'Итальянские', 'SM': 'Итальянские',
}
SPORT_EXTRA_COUNTRIES = {'US', 'UK', 'GB', 'INT'}   # міжнародны спорт бярэм і адсюль
# Мова вяшчання (з базы iptv-org) -> моўная група. Канал трапляе ў групу па мове, а не па краіне.
LANG_GROUPS = {'rus': 'Российские', 'bel': 'Белорусские', 'ukr': 'Украинские',
               'pol': 'Польские', 'deu': 'Немецкие', 'ita': 'Итальянские'}
# Тэматычныя групы: такія каналы ідуць толькі сюды (не ў моўныя групы).
THEME_GROUPS = ['Спорт', 'Кино', 'Сериалы', 'Познавательные', 'Природа', 'Новости', 'Музыка', 'Религиозные']
# Парадак груп у плэйлісце
GROUP_ORDER = ['Российские', 'Спорт', 'Кино', 'Сериалы', 'Познавательные', 'Природа', 'Новости', 'Музыка',
               'Религиозные', 'Белорусские', 'Украинские', 'Польские', 'Немецкие', 'Итальянские']
# Парадак моў унутры тэматычных груп: рускамоўныя, польскія, нямецкія, італьянскія, потым усё астатняе
THEME_LANG_ORDER = ['rus', 'pol', 'deu', 'ita']
NATURE_WORDS = re.compile(r'animal|nature|natur|wild|zoo|planet|ocean|safari|pets?\b|дикая|природ|животн|'
                          r'зоо|охот|рыбал|планета|przyroda|zwierz|tier|natura|animali', re.I)
# Дзіцячыя каналы не бярэм; гэта для тых, у каго ў базе няма жанру
KIDS_WORDS = re.compile(r'\bkika\b|gulp|yoyo|cartoon|nickelodeon|nick jr|\bnick\b|disney|boing|baby|\bkids?\b|junior|'
                        r'детск|мульт|карусель|малыш|bambini|kinder|dzieci|bajki', re.I)
RELIGIOUS_WORDS = re.compile(r'ewtn|trwam|bibel|k-tv|\bspas\b|спас|\bсоюз\b|telepace|padre pio|tv2000|'
                             r'radio maria|maryja|bible|gospel|hope channel|церк|правосл', re.I)
# Жанр па назве — для каналаў, у якіх у базе жанр не пазначаны або няправільны
MOVIE_WORDS = re.compile(r'cine|movie|film|kino|кино|синема', re.I)
THEME_OVERRIDES = {'Rai 4': 'Кино', 'Iris': 'Кино', 'Rai Movie': 'Кино', 'La7 Cinema': 'Кино', 'Cine34': 'Кино',
                   'Rai Premium': 'Сериалы', 'Top Crime': 'Сериалы', 'Giallo': 'Сериалы', 'Mediaset Extra': 'Сериалы',
                   'Rai 5': 'Познавательные', 'Rai Storia': 'Познавательные', 'Focus': 'Познавательные',
                   'DMAX': 'Познавательные', 'Россия К': 'Познавательные', 'Культура': 'Познавательные',
                   'TVP Info': 'Новости', 'TVN24': 'Новости', 'TVN24 BiS': 'Новости', 'Polsat News': 'Новости',
                   'TVP World': 'Новости', 'tagesschau24': 'Новости', 'n-tv': 'Новости', 'WELT': 'Новости',
                   'phoenix': 'Новости', 'Rai News 24': 'Новости', 'Sky TG24': 'Новости', 'TGCom24': 'Новости',
                   'Россия 24': 'Новости', 'Мир 24': 'Новости', 'Беларусь 24': 'Новости'}
# Асноўныя каналы тэматычных груп: стаяць першымі ў сваёй мове
THEME_PRIORITY = ['Матч!', 'Матч ТВ', 'КХЛ', 'Беларусь 5', 'TVP Sport', 'Sport1', 'ORF Sport+', 'Rai Sport', 'Sportitalia',
                  'Россия 24', 'Мир 24', 'Известия', 'РБК-ТВ', 'Беларусь 24', 'TVP Info', 'TVN24', 'Polsat News',
                  'tagesschau24', 'n-tv', 'WELT', 'Rai News 24', 'Sky TG24', 'Россия К', 'Беларусь 3', 'Моя Планета',
                  'Муз-ТВ', 'Спас', 'Союз', 'TV Trwam', 'EWTN Poland', 'EWTN', 'Bibel TV', 'K-TV', 'TV2000', 'Telepace 1']
# У «Спорт» сярод «астатніх» спачатку вядомыя сусветныя
WORLD_SPORT = ['Red Bull TV', 'FIFA+', 'Olympic Channel', 'beIN SPORTS XTRA', 'ESPN8 The Ocho', 'NFL Channel',
               'MLB', 'NBA', 'NHL', 'Tennis Channel', 'PGA TOUR', 'Stadium', 'World Poker Tour']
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
NAME_FIXES = {'STV.by': 'СТВ', 'BelsatTV.pl': 'Белсат'}   # няправільныя назвы ў базе
FREE_CHANNEL_IDS = {'Match.ru'}  # федэральны «Матч ТВ» бясплатны, яго пакідаем
FREE_TV_URL = 'https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8'
MAX_FAILS = 1               # паток, які сёння не прайшоў праверку, у плэйліст не трапляе
GEO_OK_COUNTRIES = {'IT', 'VA', 'SM'}   # глядач у Італіі: гео-абмежаваныя каналы гэтых краін пакідаем
# Серверы, якія замест эфіру паказваюць рэкламу або застаўку, не бярэм зусім.
BAD_HOSTS = re.compile(r'cinerama\.uz', re.I)
# Афіцыйныя серверы тэлеканалаў: з некалькіх рабочых патокаў бярэцца спачатку такі.
OFFICIAL_STREAMS = re.compile(
    r'smotrim\.ru|vgtrk|\.ntv\.ru|mirtv\.|tvc-hls|tvzvezda|1tv\.ru|matchtv|ctc\.ru|rutube\.ru|'
    r'tvr\.by|ont\.by|belarus|suspilne|tvp\.pl|polsat|tvn\.pl|rai\.it|mediaset|la7\.it|'
    r'zdf|daserste|ard-?live|wdr\.de|ndr\.de|br\.de|swr\.de|mdr\.de|hr-|rbb|dw\.com|dwamdstream', re.I)
PLACEHOLDER_MIN_CHANNELS = 3   # аднолькавы змест у столькіх розных каналаў = застаўка
HD_MIN_HEIGHT = 720            # для playlist_hd.m3u: толькі HD (720p, 1080p) і 4K
# Парадак каналаў унутры груп: спачатку гэтыя (у такім парадку), потым астатнія па алфавіце.
PRIORITY = {
    'Российские': ['ТНТ', 'Первый канал', 'Россия 1', 'НТВ', 'Пятый канал', 'Россия К', 'Культура',
                   'Россия 24', 'Общественное Телевидение России', 'ТВ Центр', 'РЕН ТВ', 'СТС', 'Домашний',
                   'ТВ-3', 'Пятница!', 'Звезда', 'Мир', 'Спас', 'Карусель', 'Муз-ТВ', 'Че!', 'Суббота!',
                   'Ю', 'ТНТ4', 'Мир 24', 'Известия', 'Москва 24'],
    'Белорусские': ['Беларусь 1', 'Беларусь 2', 'ОНТ', 'СТВ', 'Белсат', 'НТВ-Беларусь', 'РТР-Беларусь', 'ЯСНАе TV',
                    'Беларусь 4', 'Беларусь 5 Интернет', 'Первый информационный', 'Мир'],
    'Украинские': ['Перший', '1+1 Україна', 'Інтер', 'ICTV', 'СТБ', 'Новий канал', 'ТЕТ', 'два плюс два',
                   'НТН', 'К1', 'Мега', 'Еспресо TV', '5 канал', '24 канал'],
    'Польские': ['TTV', 'TVP1', 'TVP2', 'Polsat', 'TVN', 'TV4', 'TV Puls', 'TVP Info', 'TVN24', 'Polsat News',
                 'TVP Kultura', 'TVP Historia', 'TVP Polonia', 'TVP World', 'TV6', 'TVN 7', 'Puls 2',
                 'Super Polsat', 'Stopklatka TV', 'Fokus TV', 'WP TV', 'Nowa TV', 'TV Republika', 'TV Trwam'],
    'Немецкие': ['Das Erste', 'ZDF', 'RTL', 'SAT.1', 'ProSieben', 'VOX', 'kabel eins', 'RTL Zwei', '3sat', 'arte',
                 'ZDFneo', 'ZDFinfo', 'phoenix', 'tagesschau24', 'One', 'KiKA', 'BR Fernsehen', 'WDR Fernsehen',
                 'WDR', 'NDR Fernsehen', 'MDR Fernsehen', 'SWR Fernsehen', 'hr-fernsehen', 'rbb Fernsehen',
                 'n-tv', 'WELT', 'sixx', 'SAT.1 Gold', 'ProSieben Maxx', 'TELE 5', 'DMAX', 'RTL Super', 'RTLup', 'Voxup'],
    'Итальянские': ['Rai 1', 'Rai 2', 'Rai 3', 'Rete 4', 'Canale 5', 'Italia 1', 'La7', 'TV8', 'Nove', '20',
                    'Rai 4', 'Iris', 'Rai 5', 'Rai Movie', 'Rai Premium', 'Cielo', '27 Twentyseven', 'TV2000',
                    'La7 Cinema', 'Mediaset Extra', 'Rai News 24', 'Rai Storia', 'Rai Yoyo', 'Rai Gulp',
                    'Real Time', 'DMAX', 'Focus', 'Giallo', 'Top Crime', 'Boing', 'Cartoonito'],
}
# ----------------------------------------------------------------------

TRANSLIT = dict(zip('абвгдезийклмнопрстуфыэіўґ', 'abvgdeziyklmnoprstufyeiug'))
TRANSLIT.update({'ж': 'zh', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch', 'ъ': '', 'ь': '',
                 'ю': 'yu', 'я': 'ya', 'ї': 'yi', 'є': 'ye', 'ё': 'e'})

def canon(s):
    """Адзіная форма назвы для параўнання: «Первый канал» = «Pervyy kanal» = «Perviy Kanal HD»."""
    s = (s or '').lower()
    s = ''.join(TRANSLIT.get(ch, ch) for ch in s).replace('+', ' plus ')
    s = re.sub(r'\b(hd|fhd|uhd|sd|4k|hevc|orig|tv|channel|kanal|telekanal)\b', ' ', s)
    s = re.sub(r'iy\b|yy\b|yj\b|ij\b', 'y', s).replace('kh', 'h').replace('j', 'y').replace('x', 'ks')
    return re.sub(r'[\W_]+', '', s)

PRIORITY_IDX = {g: {canon(n): i for i, n in reversed(list(enumerate(lst)))} for g, lst in PRIORITY.items()}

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
    lang = {}          # асноўная мова вяшчання канала (rus, pol, deu...)
    regional = set()   # каналы, асноўная трансляцыя якіх — рэгіён або горад, а не ўся краіна
    for r in csv.DictReader(open(f'{db}/feeds.csv', encoding='utf-8')):
        if r['is_main'] == 'TRUE' and r['broadcast_area'].split(';')[0][:2] in ('s/', 'ct', 'r/'):
            regional.add(r['channel'])
        if r['is_main'] == 'TRUE' and r['languages']:
            lang.setdefault(r['channel'], r['languages'].split(';')[0])
    by_name = {}       # (назва, краіна) -> запіс: для патокаў без tvg-id (напрыклад, з Free-TV)
    for r in ch.values():
        if r.get('closed'):
            continue
        for n in [r['name']] + [x for x in r['alt_names'].split(';') if x]:
            by_name.setdefault((canon(n), r['country']), r)
    return ch, logos, regional, lang, by_name

THEME_OVERRIDES_C = {canon(k): v for k, v in THEME_OVERRIDES.items()}

COUNTRY_LANG = {'RU': 'rus', 'BY': 'bel', 'UA': 'ukr', 'PL': 'pol', 'DE': 'deu', 'AT': 'deu',
                'IT': 'ita', 'VA': 'ita', 'SM': 'ita'}

def classify(country, cats, nsfw, lang, name):
    """Група канала. Дзіцячыя і 18+ не бярэм. Тэматычныя (спорт, кіно, навіны...) — у тэматычную групу,
    астатнія — у групу сваёй мовы. Каналы чужых моў бярэм толькі ў тэматычныя групы."""
    cats = set(filter(None, cats.split(';')))
    if nsfw or cats & {'xxx', 'kids', 'animation'} or KIDS_WORDS.search(name):
        return None
    # беларускія і ўкраінскія каналы на рускай мове застаюцца ў сваёй краіне; з іншых краін — па мове
    if lang in LANG_GROUPS and lang != 'rus':
        lang_group = LANG_GROUPS[lang]          # напрыклад, Белсат (Польшча, па-беларуску) -> Белорусские
    elif country in COUNTRY_GROUPS and (not lang or lang in LANG_GROUPS):
        lang_group = COUNTRY_GROUPS[country]
    else:
        lang_group = LANG_GROUPS.get(lang)
    ours = bool(lang_group) or country in COUNTRY_GROUPS
    if 'sports' in cats:
        return 'Спорт' if ours or country in SPORT_EXTRA_COUNTRIES else None
    if not ours:
        return None
    if cats & {'news', 'business', 'weather', 'legislative'} or re.match(r'RT\b|RTД|RT Д', name):
        return 'Новости'
    if 'religious' in cats or RELIGIOUS_WORDS.search(name):
        return 'Религиозные'
    if 'music' in cats:
        return 'Музыка'
    ov = THEME_OVERRIDES_C.get(canon(name))
    if ov:
        return ov
    if 'outdoor' in cats or (cats & {'documentary', 'education', 'science', 'travel', 'culture'}
                             and NATURE_WORDS.search(name)):
        return 'Природа'
    if cats & {'documentary', 'education', 'science', 'travel', 'culture'}:
        return 'Познавательные'
    if cats & {'movies', 'classic'}:
        return 'Кино'
    if 'series' in cats:
        return 'Сериалы'
    if MOVIE_WORDS.search(name) and canon(name) not in PRIORITY_IDX.get(lang_group, {}):
        return 'Кино'
    return lang_group      # эфірныя, забаўляльныя, рэгіянальныя і інш.; None для чужых моў

def collect(iptv_dir, free_tv_text, db):
    ch, logos, regional, langs, by_name = load_db(db)
    cands = {}
    sources = [(f, open(f, encoding='utf-8', errors='ignore').read()) for f in sorted(glob.glob(f'{iptv_dir}/*.m3u'))]
    sources.append(('free-tv', free_tv_text))
    for fname, text in sources:
        fcountry = os.path.basename(fname).split('_')[0].split('.')[0].upper()
        for e in parse_m3u(text):
            url = e['url']
            if 'twitch.tv' in url or 'youtube.com' in url or BAD_HOSTS.search(url):
                continue
            tid = e['attrs'].get('tvg-id', '').split('@')[0]
            rec = ch.get(tid)
            if rec and rec.get('closed'):
                continue
            if not rec:   # няма tvg-id: шукаем канал у базе па назве і краіне
                c0 = e['attrs'].get('tvg-country', fcountry).upper()
                rec = by_name.get((canon(clean_name(e['name'])), c0))
                if rec: tid = rec['id']
            country = (rec['country'] if rec else e['attrs'].get('tvg-country', fcountry)).upper()
            name = clean_name(rec['name'] if rec else e['name'])
            lang = langs.get(tid) or COUNTRY_LANG.get(country)
            if rec and (country in ('RU', 'BY', 'UA') or lang in ('rus', 'bel', 'ukr')):
                cyr = [n for n in rec['alt_names'].split(';') if re.search('[а-яёіўє]', n, re.I)]
                if cyr: name = clean_name(cyr[0])
            name = NAME_FIXES.get(tid, name)
            if tid not in FREE_CHANNEL_IDS and PAID_BRANDS.search(name) and not OFFICIAL_HOSTS.search(url + fname):
                continue
            grp = classify(country, rec['categories'] if rec else '', rec and rec['is_nsfw'] == 'TRUE', lang, name)
            if not grp:
                continue
            key = tid or norm(name) + '.' + country.lower()
            c = cands.setdefault(key, {'id': key, 'name': name, 'country': country, 'group': grp, 'lang': lang,
                                       'regional': bool(rec) and tid in regional,
                                       'logo': logos.get(tid) or e['attrs'].get('tvg-logo', ''),
                                       'alt': (rec['alt_names'].split(';') if rec and rec['alt_names'] else []),
                                       'streams': []})
            if url not in {s['url'] for s in c['streams']}:
                c['streams'].append({'url': url, 'opts': e['opts'], 'q': quality(e['name']),
                                     'not247': 'Not 24/7' in e['name']})
    # аднолькавыя каналы з рознымі id (напрыклад, два «Canale 5») зліваем у адзін
    merged = {}
    for c in cands.values():
        k = (c['group'], canon(c['name']))
        if k in merged:
            m = merged[k]
            m['streams'] += [x for x in c['streams'] if x['url'] not in {y['url'] for y in m['streams']}]
            m['alt'] = list(dict.fromkeys(m['alt'] + c['alt'] + [c['name']]))
            if not m['logo']: m['logo'] = c['logo']
            m['ids'] = m.get('ids', [m['id']]) + [c['id']]
        else:
            merged[k] = c
    return list(merged.values())

# ------------------------------------------------------- праверка патокаў
GEO = (401, 403, 451)

def looks_like_video(b):
    """Пачатак сегмента: MPEG-TS (0x47), fMP4 (ftyp/moof/styp), аўдыя AAC/ID3. HTML/заглушка не падыходзіць."""
    if not b:
        return False
    if b[0] == 0x47 or b[:3] == b'ID3' or (len(b) > 1 and b[0] == 0xFF and (b[1] & 0xF0) == 0xF0):
        return True
    return any(t in b[:64] for t in (b'ftyp', b'moof', b'styp', b'sidx'))

async def check_one(sess, s, sem):
    """Поўная праверка: майстар-плэйліст -> плэйліст сегментаў -> сам відэасегмент.
    Вяртае (стан, адбітак, вышыня кадра). Стан: ok / geo (доступ забаронены) / dead."""
    hdr = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36'}
    for o in s['opts']:
        if 'http-user-agent=' in o: hdr['User-Agent'] = o.split('=', 1)[1]
        if 'http-referrer=' in o: hdr['Referer'] = o.split('=', 1)[1]
    async def get(url, n=65536):
        async with sess.get(url, headers=hdr, allow_redirects=True) as r:
            return r.status, str(r.url), (await r.content.read(n)) if r.status in (200, 206) else b''
    result = ('dead', None, None)
    async with sem:
        for attempt in range(2):          # другая спроба: адсеяць выпадковыя збоі сеткі
            try:
                st, url, raw = await get(s['url'])
                if st in GEO:
                    return 'geo', None, None
                if st != 200:
                    result = ('dead', None, None); continue
                body = raw.decode('utf-8', 'ignore')
                if '<MPD' in body:                      # DASH
                    return 'ok', None, None
                if '#EXTM3U' not in body:
                    return ('ok', None, None) if looks_like_video(raw) else ('dead', None, None)
                heights = [int(h) for h in re.findall(r'RESOLUTION=\d+x(\d+)', body)]
                height = max(heights) if heights else None
                lines = [l.strip() for l in body.splitlines() if l.strip() and not l.startswith('#')]
                if '#EXT-X-STREAM-INF' in body and lines:
                    # бярэм варыянт з найбольшым разрозненнем, бо яго і будзе гуляць плэер на ТБ
                    variants = re.findall(r'#EXT-X-STREAM-INF:([^\n]*)\n\s*([^#\s][^\n]*)', body)
                    best = max(variants, key=lambda v: int((re.search(r'RESOLUTION=\d+x(\d+)', v[0]) or [0, 0])[1]))[1].strip() if variants else lines[0]
                    st, url, raw = await get(urljoin(url, best))
                    if st != 200:
                        return ('geo' if st in GEO else 'dead'), None, height
                    body = raw.decode('utf-8', 'ignore')
                    lines = [l.strip() for l in body.splitlines() if l.strip() and not l.startswith('#')]
                if not lines:
                    result = ('dead', None, height); continue
                # не самы апошні сегмент: на CDN ён часам яшчэ не гатовы, і рабочы канал выглядае мёртвым
                seg = urljoin(url, lines[max(0, len(lines) // 2 - attempt)])
                st2, _, data = await get(seg, 2048)
                if st2 in GEO:
                    return 'geo', None, height
                encrypted = '#EXT-X-KEY:METHOD=AES' in body or 'SAMPLE-AES' in body   # зашыфраваныя сегменты не распазнаць па байтах
                if st2 not in (200, 206) or not (encrypted or looks_like_video(data)):
                    result = ('dead', None, height); continue
                return 'ok', fingerprint(body), height
            except Exception:
                result = ('dead', None, None)
    return result

def fingerprint(media_playlist):
    """Адбітак плэйліста сегментаў: калі ён аднолькавы ў розных каналаў, гэта адна і тая ж застаўка."""
    seq = re.search(r'#EXT-X-MEDIA-SEQUENCE:(\d+)', media_playlist)
    segs = [l.split('?')[0].rsplit('/', 1)[-1] for l in media_playlist.splitlines() if l and not l.startswith('#')]
    if len(segs) < 2:
        return None
    return (seq.group(1) if seq else '') + '|' + '|'.join(segs[-3:])

async def check_all(streams):
    import aiohttp
    sem = asyncio.Semaphore(150)
    tmo = aiohttp.ClientTimeout(total=20, connect=8)
    async with aiohttp.ClientSession(timeout=tmo, connector=aiohttp.TCPConnector(ssl=False, limit=0)) as sess:
        res = await asyncio.gather(*(check_one(sess, s, sem) for s in streams))
    return dict(zip((s['url'] for s in streams), res))

WORLD_SPORT_C = [canon(n) for n in WORLD_SPORT]
ALL_PRIORITY = {canon(n): i for i, n in reversed(list(enumerate(THEME_PRIORITY)))}
for _g, _lst in PRIORITY.items():
    for _i, _n in enumerate(_lst):
        ALL_PRIORITY.setdefault(canon(_n), 100 + _i)

def sort_key(c):
    """Моўныя групы: асноўныя (PRIORITY) -> агульнанацыянальныя -> рэгіянальныя, усюды HD першымі.
    Тэматычныя: па мове (рус, пол, ням, італ, астатнія), унутры — асноўныя, потым HD, потым па назве."""
    g = GROUP_ORDER.index(c['group'])
    h = -(c['best'].get('h') or 0)
    cn = canon(c['name'])
    if c['group'] in THEME_GROUPS:
        lang = THEME_LANG_ORDER.index(c['lang']) if c['lang'] in THEME_LANG_ORDER else len(THEME_LANG_ORDER)
        world = next((i for i, w in enumerate(WORLD_SPORT_C) if cn.startswith(w)), 999) if c['group'] == 'Спорт' else 999
        return (g, lang, min(world, ALL_PRIORITY.get(cn, 999)), h, c['name'].lower())
    return (g, PRIORITY_IDX.get(c['group'], {}).get(cn, 999), 1 if c['regional'] else 0, h, c['name'].lower())

def shown_group(c):
    return c['group']

def esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')

# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--iptv', required=True); ap.add_argument('--db', required=True)
    ap.add_argument('--free-tv', required=True); ap.add_argument('--out', required=True)
    ap.add_argument('--base-url', default=''); ap.add_argument('--state', default='')
    ap.add_argument('--no-check', action='store_true'); ap.add_argument('--work', default='.')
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
    # застаўкі: аднолькавы змест у некалькіх розных каналаў
    fp_chans = {}
    for c in chans:
        for s in c['streams']:
            fp = (res.get(s['url']) or (None, None, None))[1]
            if fp: fp_chans.setdefault(fp, set()).add(c['id'])
    bad_fp = {fp for fp, ids in fp_chans.items() if len(ids) >= PLACEHOLDER_MIN_CHANNELS}
    if bad_fp:
        print(f'Застаўкі замест эфіру: {sum(len(fp_chans[f]) for f in bad_fp)} патокаў')
    new_state, final = {}, []
    for c in chans:
        alive = []
        for s in c['streams']:
            st = dict(state.get(s['url'], {'fails': 0, 'ever_ok': False}))
            r, fp, height = res.get(s['url'], ('ok', None, None))
            s['h'] = height or s['q']   # вышыня кадра: з патоку, а калі невядома, з подпісу (1080p)
            if fp in bad_fp:
                new_state[s['url']] = {'fails': MAX_FAILS, 'ever_ok': False, 'placeholder': True}
                continue
            if r == 'ok':
                st = {'fails': 0, 'ever_ok': True, 'last_ok': today}
            elif r == 'geo':
                st['fails'] = st.get('fails', 0)   # не лічым памылкай: можа быць гео-абмежаванне
                st['geo'] = True
            else:
                st['fails'] = st.get('fails', 0) + 1
            new_state[s['url']] = st
            usable = (r == 'ok') or (st.get('ever_ok') and st['fails'] < MAX_FAILS) or \
                     (r == 'geo' and c['country'] in GEO_OK_COUNTRIES)
            if usable:
                shifted = bool(re.search(r'plus\d|_\+\d|orbita|_moscow\+', s['url'], re.I))  # версіі са зрухам часу (+1, +2...)
                official = bool(OFFICIAL_STREAMS.search(s['url']))
                # патокі з голым IP-адрасам — звычайна чужыя ретрансляцыі, часта з абмежаваннем доступу
                bare_ip = bool(re.match(r'https?://\d+\.\d+\.\d+\.\d+', s['url']))
                alive.append((r == 'ok', not shifted, official, not bare_ip, not s['not247'], s['h'], s))
        if alive:
            alive.sort(key=lambda t: t[:6], reverse=True)
            c['best'] = alive[0][6]
            hd = [t[6] for t in alive if t[6]['h'] >= HD_MIN_HEIGHT]
            c['best_hd'] = hd[0] if hd else None
            final.append(c)
    final.sort(key=sort_key)
    epg_url = f'{a.base_url.rstrip("/")}/epg.xml.gz' if a.base_url else 'epg.xml.gz'
    def write_playlist(fname, key):
        n = 0
        with open(os.path.join(a.out, fname), 'w', encoding='utf-8') as f:
            f.write(f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"\n')
            for c in final:
                st = c.get(key)
                if not st:
                    continue
                name = c['name'] + (' 4K' if key == 'best_hd' and st['h'] >= 2160 and '4k' not in c['name'].lower() else '')
                f.write(f'#EXTINF:-1 tvg-id="{c["id"]}" tvg-name="{esc(c["name"])}" tvg-logo="{c["logo"]}" '
                        f'group-title="{shown_group(c)}",{name}\n')
                for o in st['opts']: f.write(o + '\n')
                f.write(st['url'] + '\n')
                n += 1
        return n
    write_playlist('playlist.m3u', 'best')
    hd_count = write_playlist('playlist_hd.m3u', 'best_hd')
    json.dump(new_state, open(os.path.join(a.out, 'state.json'), 'w'))
    json.dump([dict({k: c[k] for k in ('id', 'name', 'alt', 'country', 'group')}, ids=c.get('ids', [c['id']])) for c in final],
              open(os.path.join(a.work, 'channels.json'), 'w'), ensure_ascii=False)
    matched = 0   # epg.py дапіша колькасць каналаў з праграмай
    from collections import Counter
    stats = Counter(c['group'] for c in final)
    hd_stats = Counter(c['group'] for c in final if c.get('best_hd'))
    report = {'updated': datetime.now(timezone.utc).isoformat(timespec='minutes'), 'channels': len(final),
              'channels_hd': hd_count, 'with_epg': matched, 'groups': {g: stats.get(g, 0) for g in GROUP_ORDER},
              'groups_hd': {g: hd_stats.get(g, 0) for g in GROUP_ORDER}}
    json.dump(report, open(os.path.join(a.out, 'stats.json'), 'w'), ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))

if __name__ == '__main__':
    main()
