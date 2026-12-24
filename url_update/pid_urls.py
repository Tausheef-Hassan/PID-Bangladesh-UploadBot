# pid_urls.py
# Maps PID's dead photo URLs to the ones on its new site, and puts the new image
# URL and the photo's page URL into {{Source-PID}} on Commons.
#
# How a photo is matched
#   The bot cut the caption off PID's image, saved the rest as JPEG and uploaded
#   it. So: take PID's image from the new site, cut it at the height the Commons
#   file has, save it the same way, and compare the SHA-1 with the one Commons
#   reports. Equal means it is that photo; nothing is downloaded from Commons.
#   The publication time narrows each photo to a few candidates first: PID's new
#   site shows migrated photos exactly 6 hours later than the old one did.
#
# Stages (each appends to its own file in DATA_DIR and resumes where it stopped)
#   listing    all photos on PID's site             -> url_listing.json
#   commons    files using {{Source-PID}}           -> url_commons.jsonl
#   match      exact match, photo by photo          -> url_matches.jsonl
#   fallback   side-cropped / re-cropped leftovers  -> url_fallback.jsonl
#   chart      old URL -> new URL, plus the to-do list for volunteers
#   edit       {{Source-PID}} on Commons (only reports unless --live)
#   archive    both URLs to the Wayback Machine (only reports unless --live)
#
#   python pid_urls.py run            # listing .. edit, reporting only
#   python pid_urls.py run --live     # the same, saving to Commons + Wayback
#
# A heartbeat lock lets an hourly job act as watchdog: it exits while another
# copy is alive and otherwise resumes the work.

import argparse
import bisect
import csv
import hashlib
import io
import json
import os
import re
import socket
import sys
import threading
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import quote, unquote

import numpy as np
import requests
from PIL import Image, ImageFile, ImageOps

sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
ImageFile.LOAD_TRUNCATED_IMAGES = True      # as the bot does

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get('PID_URLS_DATA') or os.environ.get('TOOL_DATA_DIR') or os.path.join(HERE, 'data')
SITE = 'https://pressinform.gov.bd'
API = 'https://commons.wikimedia.org/w/api.php'
CHART_PREFIX = 'User:PID-Bangladesh-UploadBot/URLMap/'
SHIFT = timedelta(hours=6)                  # new site's time minus the old one
BEAT_EVERY = 30                             # seconds between lock refreshes
STUCK_AFTER = 25 * 60                       # no progress for this long counts as hung
MAX_MB = int(os.environ.get('PID_URLS_MAX_MB', 1800))
WORKERS = 5                                 # connections to PID, same as the bot
BATCH = 50                                  # photos held in memory at a time
VISUAL_MIN = 0.97                           # correlation needed for a suggestion

session = requests.Session()
session.headers['User-Agent'] = 'PID-Bangladesh-UploadBot/2.0 (Commons URL maintenance)'
pid = requests.Session()
pid.headers['User-Agent'] = session.headers['User-Agent']
# PID's server leaves out its intermediate certificate; pid-ca.pem supplies it.
if os.path.exists(os.path.join(HERE, 'pid-ca.pem')):
    pid.verify = os.path.join(HERE, 'pid-ca.pem')


# ── files, log, lock ──────────────────────────────────────────────────────────

def path(name):
    return os.path.join(DATA_DIR, name)


def read_jsonl(name):
    """Every complete record; a line cut off by a kill is dropped."""
    out = []
    if os.path.exists(path(name)):
        with open(path(name), encoding='utf-8') as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def append_jsonl(name, records):
    p, torn = path(name), False
    if name not in _checked and os.path.exists(p) and os.path.getsize(p):
        with open(p, 'rb') as f:
            f.seek(-1, os.SEEK_END)
            torn = f.read() != b'\n'
    _checked.add(name)
    with open(p, 'a', encoding='utf-8') as f:
        if torn:
            f.write('\n')
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


_checked = set()


def log(*a):
    print(time.strftime('[%Y-%m-%d %H:%M:%S]', time.gmtime()), *a)


_progress = time.time()
_stop = threading.Event()


def beat():
    """Call whenever work has moved on; keep_alive() writes the lock file."""
    global _progress
    _progress = time.time()


def write_lock():
    tmp = path('url.lock.%s' % os.getpid())
    with open(tmp, 'w') as f:
        json.dump({'beat': time.time(), 'host': socket.gethostname(), 'pid': os.getpid()}, f)
    os.replace(tmp, path('url.lock'))


def keep_alive():
    """Refresh the lock while work moves on. A killed copy stops at once, a hung
    one after STUCK_AFTER, and then another copy may take over."""
    while not _stop.wait(BEAT_EVERY):
        if time.time() - _progress < STUCK_AFTER:
            try:
                write_lock()
            except OSError as e:                       # NFS hiccup: try again next time
                log('lock not written:', e)


def read_lock():
    try:
        with open(path('url.lock')) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def take_lock():
    """False if another copy is alive, judged by watching whether its lock moves."""
    first = read_lock()
    until = time.time() + BEAT_EVERY * 3 + 5
    while first and time.time() - first.get('beat', 0) < STUCK_AFTER and time.time() < until:
        time.sleep(min(5, BEAT_EVERY))
        now = read_lock()
        if not now:
            break
        if now.get('beat') != first.get('beat'):
            return False
    if first:
        log('Resuming the work of', first.get('host'))
    beat()
    write_lock()
    time.sleep(min(3, BEAT_EVERY))                     # two copies starting together: the last writer goes on
    mine = read_lock() or {}
    if (mine.get('host'), mine.get('pid')) != (socket.gethostname(), os.getpid()):
        return False
    _stop.clear()
    threading.Thread(target=keep_alive, daemon=True).start()
    return True


def memory_mb():
    """Memory in use now (Linux), else 0."""
    try:
        with open('/proc/self/status') as f:
            return int(re.search(r'VmRSS:\s+(\d+)', f.read())[1]) // 1024
    except (OSError, TypeError):
        return 0


class Restart(Exception):
    """Memory is getting tight: start afresh and resume from the files."""


# ── small helpers ─────────────────────────────────────────────────────────────

def norm(url):
    """Same photo, same key: ignores http/https, the old portal host and %20."""
    url = re.sub(r'^https?://', '', url.strip())
    return unquote(url.replace('pressinform.portal.gov.bd/sites', 'pressinform.gov.bd/sites'))


def wiki_url(url):
    """`url` in a form Commons stores unchanged. Saving rewrites some Bangla
    letters (য়, ড়, ঢ়) to another encoding, and PID's site then answers 404."""
    return url if unicodedata.normalize('NFC', url) == url else quote(url, safe=':/%')


def page_key(url):
    """The same photo page however its address was copied."""
    return unicodedata.normalize('NFC', unquote(url)).replace('http://', 'https://')


def get(s, url, tries=5, **kw):
    for n in range(tries):
        try:
            r = s.get(url, timeout=90, **kw)
        except requests.RequestException as e:
            if n == tries - 1:
                raise
            log('retry after', type(e).__name__)
            time.sleep(5 * (n + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            if n == tries - 1:
                r.raise_for_status()
            wait = r.headers.get('retry-after', '')
            time.sleep(int(wait) if wait.isdigit() else 10 * (n + 1))
            beat()
            continue
        r.raise_for_status()
        return r


def api(**params):
    for n in range(6):
        r = get(session, API, params=dict(params, format='json', formatversion=2)).json()
        if 'error' not in r:
            return r
        if r['error'].get('code') not in ('ratelimited', 'readonly', 'internal_api_error_DBQueryError'):
            raise RuntimeError(r['error'])
        time.sleep(10 * (n + 1))
    raise RuntimeError(r['error'])


MONTHS = {unicodedata.normalize('NFC', k): v for k, v in {
    'জানুয়ারি': 1, 'জানুয়ারী': 1, 'ফেব্রুয়ারি': 2, 'ফেব্রুয়ারী': 2, 'মার্চ': 3, 'এপ্রিল': 4,
    'মে': 5, 'জুন': 6, 'জুলাই': 7, 'আগস্ট': 8, 'আগষ্ট': 8, 'সেপ্টেম্বর': 9, 'অক্টোবর': 10,
    'নভেম্বর': 11, 'ডিসেম্বর': 12}.items()}


def page_date(html):
    """Publication time shown on a photo's page, or None."""
    text = re.sub(r'<[^>]+>', ' ', html)
    m = re.search(r'(\d+)\s+([^\s,]+),?\s+(\d{4})\s+এ\s+(\d+):(\d+)\s+(AM|PM)', text)
    if not m:
        return None
    month = MONTHS.get(unicodedata.normalize('NFC', m[2]))
    if not month:
        return None
    return datetime(int(m[3]), month, int(m[1]), int(m[4]) % 12 + (12 if m[6] == 'PM' else 0), int(m[5]))


def module_date(s):
    m = re.match(r'(\d{4})-(\d\d)-(\d\d)(?:\s+(\d\d):(\d\d)(?::\d\d)?\s*([ap]m)?)?', s)
    if not m:
        return None
    h = int(m[4] or 0)
    if m[6] == 'pm' and h < 12:
        h += 12
    if m[6] == 'am' and h == 12:
        h = 0
    return datetime(int(m[1]), int(m[2]), int(m[3]), h, int(m[5] or 0))


# ── {{Source-PID}} ────────────────────────────────────────────────────────────

SOURCE = re.compile(r'\{\{\s*[Ss]ource-PID\s*\|([^{}]*)\}\}')


def source_params(inner):
    """(image URL, page URL) from the text between {{Source-PID| and }}."""
    url = page = ''
    unnamed = 0
    for part in inner.split('|'):
        m = re.match(r'\s*(url|1|2)\s*=(.*)$', part, re.S)
        if m:
            value = m[2].strip()
            if m[1] == '2':
                page = value
            elif value:
                url = value
        else:
            unnamed += 1
            if unnamed == 1:
                url = url or part.strip()
            elif unnamed == 2:
                page = part.strip()
    return url, page


def update_source(text, chart):
    """Put the new URLs into every {{Source-PID}} whose image URL is in `chart`
    ({norm(old or new image URL): (new image URL, page URL)}).
    Returns (new text, [(old, new, page)]); the text is unchanged if nothing fits."""
    done = []

    def sub(m):
        url, page = source_params(m[1])
        new = chart.get(norm(url)) if url else None
        if not new or (norm(url) == norm(new[0]) and unquote(page) == new[1]):
            return m[0]
        # An image URL that is already current keeps its exact spelling.
        img = url if norm(url) == norm(new[0]) else new[0]
        done.append((url, img, wiki_url(new[1])))
        return '{{Source-PID | url=%s | 2=%s}}' % (img, wiki_url(new[1]))
    return SOURCE.sub(sub, text), done


# ── stage: listing ────────────────────────────────────────────────────────────

BN = str.maketrans('০১২৩৪৫৬৭৮৯', '0123456789')


def parse_listing(html):
    rows = []
    for tr in re.findall(r'(?s)<tr class="table-tr">(.*?)</tr>', html):
        link = re.search(r'href="(/pages/daily-photos/[^"]+)"', tr)
        if not link or 'data-column="file"' not in tr:
            continue
        imgs = [u for u in re.findall(r'<img src="([^"]+)"', tr) if not u.endswith('/not_found.jpg')]
        title = re.search(r'(?s)data-column="title">\s*(.*?)\s*</td>', tr)
        rows.append({'page': SITE + link[1], 'imgs': imgs, 'title': title[1] if title else ''})
    return rows


def stage_listing(args):
    if os.path.exists(path('url_listing.json')) and not args.refresh:
        return
    rows, n = [], 1
    while True:
        html = get(pid, f'{SITE}/pages/daily-photos', params={'page': n, 'page_size': 50000}).text
        got = parse_listing(html)
        total = re.search(r'মোট\s+(\d+)', html)
        rows += got
        log(f'listing page {n}: {len(got)} photos')
        beat()
        if len(got) < 50000:
            break
        n += 1
    # New photos posted between two pages shift the list, so drop repeats.
    rows = list({r['page']: r for r in rows}.values())
    total = int(total[1]) if total else 0
    if total and len(rows) < total * 0.99:
        raise RuntimeError(f'PID says {total} photos but the listing gave {len(rows)}')
    with open(path('url_listing.json.tmp'), 'w', encoding='utf-8') as f:
        json.dump(rows, f, ensure_ascii=False)
    os.replace(path('url_listing.json.tmp'), path('url_listing.json'))


# ── stage: commons ────────────────────────────────────────────────────────────

def load_module_dates():
    dates = {}
    for year in range(2015, datetime.now().year + 1):
        r = api(action='query', prop='revisions', rvprop='content', rvslots='main',
                titles=f'Module:PIDDateData/{year}')
        page = r['query']['pages'][0]
        if page.get('missing'):
            continue
        lua = page['revisions'][0]['slots']['main']['content']
        for u, d in re.findall(r'\["([^"]+)"\]\s*=\s*(?:\{\s*date\s*=\s*)?"([^"]*)"', lua):
            if module_date(d):
                dates[norm(u)] = module_date(d).isoformat()
    return dates


def stage_commons(args):
    """Every file with {{Source-PID}}: its URL, old publication time and the
    SHA-1 and size of each uploaded version (volunteers overwrite with new crops)."""
    if os.path.exists(path('url_commons.done')) and not args.refresh:
        return
    if args.refresh and os.path.exists(path('url_commons.jsonl')):
        os.remove(path('url_commons.jsonl'))
    dates = load_module_dates()
    log(len(dates), 'old publication times loaded')
    common = dict(action='query', prop='revisions|imageinfo', rvprop='content', rvslots='main',
                  iiprop='sha1|size|mime|user', iilimit=10)
    seen = {r['pageid'] for r in read_jsonl('url_commons.jsonl')}
    if args.pageids:
        with open(args.pageids) as f:
            ids = [i for i in json.load(f) if i not in seen]
        calls = (dict(common, pageids='|'.join(map(str, ids[k:k + 50]))) for k in range(0, len(ids), 50))
    else:
        calls = None
    cont, state = {}, path('url_commons.continue')
    if calls is None and os.path.exists(state):
        with open(state) as f:
            cont = json.load(f)
    n = len(seen)
    while True:
        if calls is not None:
            q = next(calls, None)
            if q is None:
                break
        else:
            q = dict(common, generator='embeddedin', geititle='Template:Source-PID', geinamespace=6,
                     geilimit=50, **cont)
        pages, inner = {}, {}
        while True:                                    # one batch may need several replies
            r = api(**dict(q, **inner))
            for p in r.get('query', {}).get('pages', []):
                o = pages.setdefault(p['pageid'], {'pageid': p['pageid'], 'title': p['title'], 'ii': []})
                if p.get('revisions'):
                    o['text'] = p['revisions'][0]['slots']['main']['content']
                o['ii'] += p.get('imageinfo', [])
            c = r.get('continue', {})
            if not c or 'geicontinue' in c:
                break
            inner = c
        recs = []
        for o in pages.values():
            for m in SOURCE.finditer(o.get('text', '')):
                url, page = source_params(m[1])
                recs.append({'pageid': o['pageid'], 'title': o['title'], 'url': url, 'page': page,
                             'date': dates.get(norm(url)),
                             'versions': [[v['sha1'], v['width'], v['height']] for v in o['ii'] if v.get('sha1')]})
                break
        append_jsonl('url_commons.jsonl', [r for r in recs if r['pageid'] not in seen])
        seen |= {r['pageid'] for r in recs}
        beat()
        if len(seen) // 5000 != n // 5000:
            log(len(seen), 'Commons files read')
        n = len(seen)
        if calls is None:
            cont = {k: v for k, v in c.items() if k in ('geicontinue', 'continue')}
            if not cont:
                break
            with open(state, 'w') as f:
                json.dump(cont, f)
    log(len(seen), 'Commons files read')
    open(path('url_commons.done'), 'w').close()


# ── image work ────────────────────────────────────────────────────────────────

def decode(raw):
    """Pixels, EXIF and format, read the way the bot's image_processor does."""
    im = Image.open(io.BytesIO(raw))
    exif, fmt = im.info.get('exif'), (im.format or 'JPEG').upper()
    im = ImageOps.exif_transpose(im)
    return np.array(im.convert('RGB')), exif, fmt


def encode_sha1s(pixels, exif, fmt):
    """SHA-1 of `pixels` saved each way the bot has saved them."""
    im = Image.fromarray(pixels)
    for quality in ((95, 100) if fmt != 'PNG' else (None,)):
        for ex in ((exif, None) if exif else (None,)):
            buf = io.BytesIO()
            kw = {'exif': ex} if ex else {}
            if fmt == 'PNG':
                im.save(buf, 'PNG', optimize=True, **kw)
            else:
                im.save(buf, 'JPEG', quality=quality, **kw)
            yield hashlib.sha1(buf.getvalue()).hexdigest()


class Candidates:
    """Commons files on an old URL, looked up by publication time."""

    def __init__(self, files):
        self.files = sorted((f for f in files if f['date'] and is_old(f['url'])), key=lambda f: f['date'])
        self.times = [datetime.fromisoformat(f['date']) for f in self.files]

    def near(self, when, minutes):
        """Files published within `minutes` of the old-site time `when`."""
        d = timedelta(minutes=minutes)
        return self.files[bisect.bisect_left(self.times, when - d):bisect.bisect_right(self.times, when + d)]


def is_old(url):
    return '/sites/default/' in url


def exact_match(raw, when, cand):
    """Commons files that are exactly this PID image with the bottom cut off."""
    whole = hashlib.sha1(raw).hexdigest()
    pixels = exif = fmt = None
    tried, hits = set(), {}
    for minutes in (1, 10, 36 * 60):                   # nearest in time first
        wanted = defaultdict(list)
        for f in cand.near(when, minutes):
            for sha, w, h in f['versions']:
                if sha == whole:
                    hits[f['pageid']] = f
                wanted[(w, h)].append((sha, f))
        if hits:
            break
        if wanted and pixels is None:
            pixels, exif, fmt = decode(raw)
        for (w, h), items in wanted.items():
            if (w, h) in tried or w != pixels.shape[1] or h > pixels.shape[0]:
                continue
            tried.add((w, h))
            made = set(encode_sha1s(pixels[:h], exif, fmt))
            for sha, f in items:
                if sha in made:
                    hits[f['pageid']] = f
        if hits:
            break
    return list(hits.values())


# ── stage: match ──────────────────────────────────────────────────────────────

def fetch_photo(row):
    """(row, publication time, [(image URL, bytes or None)], error)"""
    try:
        when = page_date(get(pid, row['page']).text)
        images = []
        for u in row['imgs']:
            r = pid.get(u, timeout=90)
            images.append((u, r.content if r.status_code == 200 else None))
        return row, when, images, None
    except Exception as e:                             # noqa: BLE001 - logged, retried next run
        return row, None, [], repr(e)[:300]


def stage_match(args):
    with open(path('url_listing.json'), encoding='utf-8') as f:
        rows = json.load(f)
    files = read_jsonl('url_commons.jsonl')
    cand = Candidates(files)
    current = {norm(f['url']) for f in files if not is_old(f['url'])}
    done = {r['page'] for r in read_jsonl('url_matches.jsonl') if r['status'] != 'error'}
    if args.rows:
        rows = [r for a, b in args.rows for r in rows[a:b]]
    todo = [r for r in rows if r['page'] not in done and r['imgs'] and not all(norm(u) in current for u in r['imgs'])]
    log(f'match: {len(todo)} photos to look at, {len(done)} done earlier, {len(cand.files)} Commons files on old URLs')
    counts = defaultdict(int)
    with ThreadPoolExecutor(WORKERS) as net, ThreadPoolExecutor(args.cpu) as cpu:
        for k in range(0, len(todo), BATCH):
            def work(got):
                row, when, images, err = got
                base = {'page': row['page'], 'title': row['title'], 'date': when.isoformat() if when else None}
                if err or not when:
                    return [dict(base, status='error', error=err or 'no date on page')]
                out = []
                for url, raw in images:
                    if raw is None:
                        out.append(dict(base, img=url, status='image_missing'))
                        continue
                    try:
                        hits = exact_match(raw, when - SHIFT, cand)
                    except Exception as e:             # noqa: BLE001
                        out.append(dict(base, img=url, status='error', error=repr(e)[:300]))
                        continue
                    out.append(dict(base, img=url, status='exact' if hits else 'no_match',
                                    pageids=[h['pageid'] for h in hits], old=sorted({h['url'] for h in hits})))
                return out
            recs = [r for rs in cpu.map(work, net.map(fetch_photo, todo[k:k + BATCH])) for r in rs]
            append_jsonl('url_matches.jsonl', recs)    # the images are dropped here
            for r in recs:
                counts[r['status']] += 1
            beat()
            n = min(k + BATCH, len(todo))
            if (k // BATCH) % 4 == 3 or n == len(todo):
                log(f'match {n}/{len(todo)}: {dict(counts)}, {memory_mb()} MB')
            if memory_mb() > MAX_MB:
                raise Restart


# ── stage: fallback ───────────────────────────────────────────────────────────

def locate(photo, thumb, width):
    """Find a Commons thumbnail inside a PID image. `width` is the Commons
    file's real width. Returns (correlation, x, y) with x, y in PID pixels."""
    import cv2
    f = thumb.shape[1] / width
    big = cv2.resize(photo, (round(photo.shape[1] * f), round(photo.shape[0] * f)), interpolation=cv2.INTER_AREA)
    if big.shape[0] < thumb.shape[0] - 2 or big.shape[1] < thumb.shape[1] - 2:
        return 0.0, 0, 0
    thumb = thumb[:big.shape[0], :big.shape[1]]
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(big, thumb, cv2.TM_CCOEFF_NORMED))
    return float(score), round(x / f), round(y / f)


def exact_at(pixels, exif, fmt, sha, w, h, x, y, slack=4):
    """Is the w×h cut near (x, y), saved as the bot saves it, exactly this file?"""
    H, W = pixels.shape[:2]
    for yy in ([0] if y <= slack else range(max(0, y - slack), min(H - h, y + slack) + 1)):
        for xx in range(max(0, x - slack), min(W - w, x + slack) + 1):
            if yy + h <= H and sha in encode_sha1s(pixels[yy:yy + h, xx:xx + w], exif, fmt):
                return True
    return False


class PhotoCache:
    """The last few PID photos, decoded. Older ones are dropped to stay under
    `limit` bytes; nothing is written to disk."""

    def __init__(self, limit=200_000_000, fetch=lambda u: decode(get(pid, u).content)):
        self.limit, self.fetch, self.held = limit, fetch, {}

    def get(self, url):
        photo = self.held.pop(url, None) or self.fetch(url)
        self.held[url] = photo                         # most recently used last
        while len(self.held) > 1 and sum(p[0].nbytes for p in self.held.values()) > self.limit:
            self.held.pop(next(iter(self.held)))
        return photo


def stage_fallback(args):
    """Old-URL files with no exact match: look for them inside the PID photos of
    the same day that matched nothing. A cut that reproduces the file's SHA-1 is
    'exact_side'; a strong visual match is only a suggestion for a person."""
    matches = read_jsonl('url_matches.jsonl')
    files = read_jsonl('url_commons.jsonl')
    mapped = {norm(u) for m in matches if m['status'] == 'exact' for u in m['old']}
    done = {r['pageid'] for r in read_jsonl('url_fallback.jsonl')}
    free = sorted((m for m in matches if m['status'] == 'no_match'), key=lambda m: m['date'])
    times = [datetime.fromisoformat(m['date']) - SHIFT for m in free]
    todo = [f for f in files if is_old(f['url']) and norm(f['url']) not in mapped and f['date'] and f['versions']
            and f['pageid'] not in done]
    if args.rows and times:                            # a trial only covers part of the listing
        todo = [f for f in todo if times[0] <= datetime.fromisoformat(f['date']) <= times[-1]]
    log(f'fallback: {len(todo)} files without an exact match, {len(free)} PID photos still free')
    cache = PhotoCache()
    for n, f in enumerate(todo, 1):
        when, day = datetime.fromisoformat(f['date']), timedelta(hours=36)
        near = free[bisect.bisect_left(times, when - day):bisect.bisect_right(times, when + day)]
        near.sort(key=lambda m: abs(datetime.fromisoformat(m['date']) - SHIFT - when))
        rec = {'pageid': f['pageid'], 'title': f['title'], 'old': f['url'], 'status': 'none'}
        if near:
            sha, w, h = f['versions'][0]               # what the page shows now
            r = api(action='query', prop='imageinfo', iiprop='url|size', iiurlwidth=500, pageids=f['pageid'])
            thumb, _, _ = decode(get(session, r['query']['pages'][0]['imageinfo'][0]['thumburl']).content)
            best = (0.0, None)
            for m in near[:25]:
                pixels, exif, fmt = cache.get(m['img'])
                score, x, y = locate(pixels, thumb, w)
                if score > best[0]:
                    best = (score, m, x, y, any(exact_at(pixels, exif, fmt, s, vw, vh, x, y)
                                                for s, vw, vh in f['versions']
                                                if vw <= pixels.shape[1] and vh <= pixels.shape[0])
                            if score >= VISUAL_MIN else False)
                if best[0] > 0.995:
                    break
            if best[1]:
                rec.update(score=round(best[0], 4), img=best[1]['img'], page=best[1]['page'],
                           status='exact_side' if best[4] else 'suggest' if best[0] >= VISUAL_MIN else 'none')
        append_jsonl('url_fallback.jsonl', [rec])
        beat()
        if n % 50 == 0 or n == len(todo):
            log(f'fallback {n}/{len(todo)}, {memory_mb()} MB')
        if memory_mb() > MAX_MB:
            raise Restart


# ── stage: chart ──────────────────────────────────────────────────────────────

TODO_LINE = re.compile(r'^\*\s*\[\[:(File:[^\]]+)\]\].*?\bold:\s*(\S+).*?\bpage:[ \t]*(\S*)[ \t]*$', re.M)


def parse_volunteer_page(text, pages):
    """{norm(old URL): (image URL, page URL)} from the lines volunteers filled in.
    Only pages that are in PID's own listing are accepted; others are returned
    as problems. `pages` is {page URL: image URL}."""
    good, bad = {}, []
    known = {page_key(p): p for p in pages}
    for title, old, page in TODO_LINE.findall(text):
        if not page:
            continue
        page = page.strip('[]')
        if page_key(page) in known:
            page = known[page_key(page)]
            good[norm(old)] = (pages[page], page)
        else:
            bad.append((title, page))
    return good, bad


def build_chart(rows, files, matches, fallback, volunteer, found=()):
    """Rows of the chart, one per old URL, best evidence first. `found`: matches
    from a separate check of the leftovers (url_found.jsonl), which may also
    cover photos PID has posted again under a new address."""
    found = {norm(r['old']): r for r in found}
    by_old = defaultdict(list)
    for f in files:
        if is_old(f['url']) or norm(f['url']) in found:
            by_old[norm(f['url'])].append(f)
    options = defaultdict(list)
    for m in matches:
        if m['status'] == 'exact':
            for o in m['old']:
                options[norm(o)].append((m['date'], m['img'], m['page']))
    side = {norm(r['old']): r for r in fallback if r['status'] == 'exact_side'}
    suggest = {norm(r['old']): r for r in fallback if r['status'] == 'suggest'}
    chart = []
    for key, fs in by_old.items():
        row = {'old_url': fs[0]['url'], 'new_url': '', 'page_url': '', 'how': '', 'files': [f['title'] for f in fs],
               'suggestion': '', 'date': fs[0]['date'] or ''}
        if key in volunteer:
            row.update(new_url=volunteer[key][0], page_url=volunteer[key][1], how='volunteer')
        elif options[key]:
            # PID sometimes posted one photo twice: take the posting closest in time.
            when = datetime.fromisoformat(fs[0]['date']) + SHIFT
            best = min(options[key], key=lambda o: (abs(datetime.fromisoformat(o[0]) - when), o[2]))
            row.update(new_url=best[1], page_url=best[2], how='exact')
        elif key in side:
            row.update(new_url=side[key]['img'], page_url=side[key]['page'], how='exact_side')
        elif key in found:
            row.update(new_url=found[key]['img'], page_url=found[key]['page'], how=found[key]['how'])
        elif key in suggest:
            row['suggestion'] = suggest[key]['page']
        chart.append(row)
    return sorted(chart, key=lambda r: r['date'])


def load_pages():
    with open(path('url_listing.json'), encoding='utf-8') as f:
        rows = json.load(f)
    return rows, {r['page']: r['imgs'][0] for r in rows if len(r['imgs']) == 1}


def stage_chart(args):
    rows, pages = load_pages()
    volunteer = {}
    if args.volunteer and os.path.exists(args.volunteer):
        with open(args.volunteer, encoding='utf-8') as f:
            text = f.read()
    else:
        p = api(action='query', prop='revisions', rvprop='content', rvslots='main',
                titles=CHART_PREFIX + 'To do')['query']['pages'][0]
        text = '' if p.get('missing') else p['revisions'][0]['slots']['main']['content']
    volunteer, bad = parse_volunteer_page(text, pages)
    for title, page in bad:
        log('volunteer entry ignored, not a PID photo page:', title, page)
    chart = build_chart(rows, read_jsonl('url_commons.jsonl'), read_jsonl('url_matches.jsonl'),
                        read_jsonl('url_fallback.jsonl'), volunteer, read_jsonl('url_found.jsonl'))
    with open(path('url_chart.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['old_url', 'new_url', 'page_url', 'how', 'suggestion', 'date', 'files'])
        for r in chart:
            w.writerow([r['old_url'], r['new_url'], r['page_url'], r['how'], r['suggestion'], r['date'],
                        ' | '.join(r['files'])])
    with open(path('url_chart.json'), 'w', encoding='utf-8') as f:
        json.dump(chart, f, ensure_ascii=False)
    # The to-do page for volunteers: they paste PID's page URL after "page:".
    lines = ['Files whose photo could not be found automatically on PID\'s new site. Find the photo at '
             '[https://pressinform.gov.bd/pages/daily-photos PID\'s photo list], then paste the address of '
             'its page after <code>page:</code>. The bot checks the address and updates every file that '
             'uses the same old URL.', '']
    left = [r for r in chart if not r['new_url']]
    for r in left:
        lines.append('* [[:%s]] | date: %s | old: %s |%s page: ' % (
            r['files'][0], r['date'][:10], r['old_url'], f' suggestion: {r["suggestion"]} |' if r['suggestion'] else ''))
    with open(path('url_todo.wikitext'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    how = defaultdict(int)
    for r in chart:
        how[r['how'] or ('suggestion' if r['suggestion'] else 'not found')] += 1
    log('chart:', dict(how))


# ── stage: edit ───────────────────────────────────────────────────────────────

SUMMARY = 'Bot: PID changed its website; updated the image URL and added the photo page URL in {{Source-PID}}'


def load_chart():
    """What update_source needs: old URLs, and current URLs that only lack the page."""
    rows, _ = load_pages()
    chart = {norm(u): (u, r['page']) for r in reversed(rows) for u in r['imgs']}
    with open(path('url_chart.json'), encoding='utf-8') as f:
        for r in json.load(f):
            if r['new_url']:
                chart[norm(r['old_url'])] = (r['new_url'], r['page_url'])
    return chart


def settled_after(matches):
    """While matching is still going: the old-site time after which every
    possible match has been seen (photos are matched newest first, and a file is
    compared with photos up to 36 hours away)."""
    dates = [m['date'] for m in matches if m.get('date')]
    return (datetime.fromisoformat(min(dates)) - SHIFT + timedelta(hours=37)).isoformat() if dates else '9999'


def stage_edit(args, settled=None, failed=None, stop=None):
    """`settled`: leave files on old URLs published before this for later.
    `failed`: page ids that already failed in this run; the next run retries them.
    `stop`: event that ends the editing early."""
    failed = set() if failed is None else failed
    chart = load_chart()
    name = 'url_edits.jsonl' if args.live else 'url_edits_dry.jsonl'
    if not args.live and os.path.exists(path(name)):
        os.remove(path(name))
    done = {r['pageid'] for r in read_jsonl(name) if r['status'] != 'error'}
    todo = [f for f in read_jsonl('url_commons.jsonl')
            if f['pageid'] not in done and f['pageid'] not in failed and norm(f['url']) in chart
            and not (settled and is_old(f['url']) and (f['date'] or '') < settled)]
    if args.limit:
        todo = todo[:args.limit]
    log(f'edit ({"LIVE" if args.live else "report only"}): {len(todo)} files')
    if not todo:
        return
    if args.live:
        os.environ.setdefault('PYWIKIBOT_DIR', DATA_DIR)
        # Pywikibot edits slower for each process listed here, and killed copies
        # stay listed for hours. Live processes add themselves again.
        ctrl = os.path.join(os.environ['PYWIKIBOT_DIR'], 'throttle.ctrl')
        if 'pywikibot' not in sys.modules and os.path.exists(ctrl):
            os.remove(ctrl)
        import pywikibot
        from pywikibot import config as pwb
        pwb.put_throttle, pwb.maxlag = 1.0, 0
        site = pywikibot.Site('commons', 'commons')
        site.login()
    counts, in_a_row = defaultdict(int), 0
    for k in range(0, len(todo), 50):
        ids = [f['pageid'] for f in todo[k:k + 50]]
        if args.live:
            pages = {p.pageid: (p.title(), p.text, p) for p in site.load_pages_from_pageids(ids)}
        else:
            q = api(action='query', prop='revisions', rvprop='content', rvslots='main', pageids='|'.join(map(str, ids)))
            pages = {p['pageid']: (p['title'], p['revisions'][0]['slots']['main']['content'], None)
                     for p in q['query']['pages'] if p.get('revisions')}
        recs = []
        for i in ids:
            if stop and stop.is_set():
                break
            if i not in pages:
                recs.append({'pageid': i, 'status': 'page_gone'})
                continue
            title, text, page = pages[i]
            new, changes = update_source(text, chart)
            rec = {'pageid': i, 'title': title, 'changes': changes, 'status': 'unchanged'}
            if changes:
                rec['status'] = 'would_edit'
                if args.live:
                    try:
                        page.text = new
                        page.save(summary=SUMMARY, minor=True, bot=True, quiet=True)
                        rec['status'] = 'edited'
                    except Exception as e:             # noqa: BLE001 - logged, retried next run
                        rec.update(status='error', error=repr(e)[:300])
                        failed.add(i)
                    append_jsonl(name, [rec])
                    beat()
                    counts[rec['status']] += 1
                    in_a_row = in_a_row + 1 if rec['status'] == 'error' else 0
                    if in_a_row >= 20:
                        raise RuntimeError('20 edits failed in a row, last: ' + rec['error'])
                    continue
            recs.append(rec)
        append_jsonl(name, recs)
        for r in recs:
            counts[r['status']] += 1
        beat()
        if args.live and (k // 50) % 4 == 3:
            log(f'edit {k + len(ids)}/{len(todo)}: {dict(counts)}, {memory_mb()} MB')
        if stop and stop.is_set():
            break
        if memory_mb() > MAX_MB and not stop:
            raise Restart
    log('edit:', dict(counts))


def match_and_edit(args):
    """Live run: save matched files while the matching goes on."""
    over, failed, trouble, hurry = threading.Event(), set(), [], threading.Event()

    def editor():
        while not over.is_set():
            try:
                stage_chart(args)
                stage_edit(args, settled=settled_after(read_jsonl('url_matches.jsonl')), failed=failed,
                           stop=hurry)
            except Exception as e:                     # noqa: BLE001 - matching goes on; reported below
                log('editing stopped for now:', repr(e)[:300])
                trouble.append(e)
                if len(trouble) >= 3:
                    return
                over.wait(600)
            over.wait(120)
    t = threading.Thread(target=editor)
    t.start()
    try:
        stage_match(args)
    except BaseException:
        hurry.set()                                    # finish the page in hand, then stop
        raise
    finally:
        over.set()
        t.join()


# ── stage: archive ────────────────────────────────────────────────────────────

def stage_archive(args):
    """Image and page URL of every mapped photo, through the bot's own Wayback
    code. It keeps its own record, so the bot's hourly queue is not flooded."""
    with open(path('url_chart.json'), encoding='utf-8') as f:
        chart = [r for r in json.load(f) if r['new_url']]
    urls = list(dict.fromkeys(u for r in chart for u in (r['new_url'], r['page_url'])))
    state = {}
    for r in read_jsonl('url_archive.jsonl'):
        state[r['url']] = r['status']
    todo = [u for u in urls if state.get(u) != 'archived']
    log(f'archive ({"LIVE" if args.live else "report only"}): {len(urls)} URLs, {len(todo)} not confirmed')
    if not args.live:
        return
    sys.path.insert(0, args.bot_dir)
    import credentials
    from src import wayback
    credentials.load_ia_keys()
    stop = time.time() + args.archive_minutes * 60      # the next hourly run goes on from here
    for u in todo:
        if time.time() > stop:
            log('archive: time is up for this run')
            break
        if wayback.is_archived(u):
            status = 'archived'
        else:
            wayback.archive_to_wayback(u, _enqueue_on_fail=False, confirm=False)
            status = 'submitted'                       # confirmed by the next run
            time.sleep(args.archive_pause)
        append_jsonl('url_archive.jsonl', [{'url': u, 'status': status}])
        beat()


# ── main ──────────────────────────────────────────────────────────────────────

STAGES = {'listing': stage_listing, 'commons': stage_commons, 'match': stage_match, 'fallback': stage_fallback,
          'chart': stage_chart, 'edit': stage_edit, 'archive': stage_archive}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('stage', choices=[*STAGES, 'run'])
    ap.add_argument('--live', action='store_true', help='save to Commons and the Wayback Machine')
    ap.add_argument('--refresh', action='store_true', help='read the listing and Commons again')
    ap.add_argument('--rows', nargs='*', type=lambda s: tuple(map(int, s.split(':'))), help='trial: listing rows a:b')
    ap.add_argument('--pageids', help='trial: JSON list of Commons page ids')
    ap.add_argument('--volunteer', help='read the to-do list from this file, not from Commons')
    ap.add_argument('--limit', type=int, help='edit at most this many files')
    ap.add_argument('--cpu', type=int, default=2)
    ap.add_argument('--bot-dir', default=os.path.dirname(HERE))
    ap.add_argument('--archive-pause', type=float, default=15)
    ap.add_argument('--archive-minutes', type=float, default=50)
    args = ap.parse_args()
    os.makedirs(DATA_DIR, exist_ok=True)
    reported = path('url_report.done')                  # keeps the watchdog from repeating a finished report
    if args.stage == 'run' and not args.live and os.path.exists(reported):
        log('Report already finished; delete', reported, 'to make it again.')
        return
    if not take_lock():
        log('Another copy is running. Nothing to do.')
        return
    again = False
    try:
        for name in (STAGES if args.stage == 'run' else [args.stage]):
            if name == 'match' and args.stage == 'run' and args.live:
                match_and_edit(args)
            else:
                STAGES[name](args)
        if args.stage == 'run' and not args.live:
            open(reported, 'w').close()
    except Restart:
        log(f'{memory_mb()} MB in use: restarting to free memory')
        again = True
    finally:
        _stop.set()
        time.sleep(1)                                  # let a lock refresh in progress finish
        if os.path.exists(path('url.lock')):
            os.remove(path('url.lock'))
    if again:
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), *sys.argv[1:]])


if __name__ == '__main__':
    main()
