# name_resolver.py
# Replaces people's names in Bengali OCR text with their English Wikidata
# label before translation, so Gemini never has to recall who a person is —
# left to itself it swaps in whoever it remembers holding the post.
#
# Reads the Toolforge Wikidata replica. Fails open: if the replica cannot be
# reached the text passes through unchanged and translation runs as before.

import difflib
import os
import re
import threading
import unicodedata

import pymysql

from config import logger

MIN_WORDS, MAX_WORDS = 2, 5     # one-word labels collide with ordinary words
# Case endings Bengali glues onto the last word of a name (ইউনূসের, ইউনূসকে).
SUFFIXES = ('দের', 'এর', 'ের', 'কে', 'রা', 'র')
_TOKEN = re.compile(r'[^\s,;:।!?()"\'‘’“”/]+')

_local = threading.local()
_disabled_logged = False

# The names (wbt_* tables) and the pages live on two servers, so no query can
# join them: names first, then which of the items are people, then the English.
_TERMS, _PAGES = 'termstore.wikidatawiki', 'wikidatawiki'

_CANDIDATES_SQL = """
SELECT x.wbx_text, it.wbit_item_id
FROM wbt_text x
JOIN wbt_text_in_lang xl ON xl.wbxl_text_id = x.wbx_id AND xl.wbxl_language = 'bn'
JOIN wbt_term_in_lang tl ON tl.wbtl_text_in_lang_id = xl.wbxl_id
JOIN wbt_type ty ON ty.wby_id = tl.wbtl_type_id AND ty.wby_name IN ('label', 'alias')
JOIN wbt_item_terms it ON it.wbit_term_in_lang_id = tl.wbtl_id
WHERE x.wbx_text IN %s
"""

# Q5 is the "instance of: human" filter: the replica has no statements table,
# but every item links to the entities its claims name. Q902 is Bangladesh.
# STRAIGHT_JOIN: left alone, MariaDB starts from the 12 million links to Q5.
_PEOPLE_SQL = """
SELECT STRAIGHT_JOIN p.page_title, lt.lt_title, pp.pp_value
FROM page p
JOIN pagelinks pl ON pl.pl_from = p.page_id
JOIN linktarget lt ON lt.lt_id = pl.pl_target_id
                  AND lt.lt_namespace = 0 AND lt.lt_title IN ('Q5', 'Q902')
LEFT JOIN page_props pp ON pp.pp_page = p.page_id AND pp.pp_propname = 'wb-sitelinks'
WHERE p.page_namespace = 0 AND p.page_title IN %s
"""

_ENGLISH_SQL = """
SELECT it.wbit_item_id, x.wbx_text
FROM wbt_item_terms it
JOIN wbt_term_in_lang tl ON tl.wbtl_id = it.wbit_term_in_lang_id
JOIN wbt_type ty ON ty.wby_id = tl.wbtl_type_id AND ty.wby_name = 'label'
JOIN wbt_text_in_lang xl ON xl.wbxl_id = tl.wbtl_text_in_lang_id AND xl.wbxl_language = 'en'
JOIN wbt_text x ON x.wbx_id = xl.wbxl_text_id
WHERE it.wbit_item_id IN %s
"""


def _connection(name):
    """One connection per server and worker thread, revived if it dropped."""
    conns = _local.__dict__.setdefault('conns', {})
    conn = conns.get(name)
    if conn is None:
        timeout = getattr(_local, 'timeout', None)
        conn = conns[name] = pymysql.connect(
            host=f'{name}.analytics.db.svc.wikimedia.cloud',
            user=os.environ['TOOL_REPLICA_USER'],
            password=os.environ['TOOL_REPLICA_PASSWORD'],
            database='wikidatawiki_p',
            charset='utf8mb4',
            connect_timeout=min(10, timeout or 10),
            read_timeout=timeout or 60,
        )
    else:
        conn.ping(reconnect=True)
    return conn


def _query(name, sql, values):
    with _connection(name).cursor() as cur:
        cur.execute(sql, (tuple(values),))
        return [tuple(_text(v) for v in row) for row in cur.fetchall()]


def _text(v):
    return v.decode('utf-8') if isinstance(v, (bytes, bytearray)) else v


def _lookup(keys):
    """Ask the replica. Returns rows of (bengali, qid, english, rank)."""
    found = [(bn, int(item)) for bn, item in _query(_TERMS, _CANDIDATES_SQL, keys)]
    if not found:
        return []
    links, sitelinks = {}, {}
    for title, target, count in _query(_PAGES, _PEOPLE_SQL, {f'Q{i}' for _, i in found}):
        links.setdefault(int(title[1:]), set()).add(target)
        sitelinks[int(title[1:])] = int(count or 0)
    people = {i for i, targets in links.items() if 'Q5' in targets}
    if not people:
        return []
    english = {int(i): en for i, en in _query(_TERMS, _ENGLISH_SQL, people)}
    # PID photographs people in Bangladesh: a namesake from elsewhere ranks lower.
    return [(bn, f'Q{i}', english[i], sitelinks[i] + (1000 if 'Q902' in links[i] else 0))
            for bn, i in found if i in english]


# ── Does the English sound like the Bengali? ──
# Wikidata aliases also hold phrases: "জাতির জনক" is Mahatma Gandhi, "বাংলাদেশে
# নিযুক্ত" a Japanese ambassador. Comparing the consonants keeps those out.

_BN_SOUND = {c: s for cs, s in (
    ('কখ', 'k'), ('গঘ', 'g'), ('চছশষস', 's'), ('জঝয', 'j'), ('টঠতথৎ', 't'), ('ডঢদধ', 'd'),
    ('নণঙঞং', 'n'), ('প', 'p'), ('ফ', 'f'), ('বভ', 'b'), ('ম', 'm'), ('র', 'r'), ('ল', 'l')) for c in cs}
_EN_SOUND = (('sch', 's'), ('sh', 's'), ('tch', 's'), ('ch', 's'), ('ck', 'k'), ('kh', 'k'), ('gh', 'g'),
             ('ph', 'f'), ('th', 't'), ('dh', 'd'), ('bh', 'b'), ('ce', 's'), ('ci', 's'), ('c', 'k'),
             ('q', 'k'), ('x', 'ks'), ('z', 'j'), ('v', 'b'))


def _sounds_alike(bengali, english):
    bn = unicodedata.normalize('NFC', bengali)
    for a, b in (('\u09a1\u09bc', 'র'), ('\u09a2\u09bc', 'র'), ('\u09af\u09bc', ''), ('্য', '')):
        bn = bn.replace(a, b)
    bn = ''.join(_BN_SOUND.get(c, '') for c in bn)
    en = ''.join(c for c in unicodedata.normalize('NFKD', english.lower()) if c.isascii() and c.isalpha())
    for a, b in _EN_SOUND:
        en = en.replace(a, b)
    en = re.sub('[aeiouwyh]', '', en)
    bn, en = (re.sub(r'(.)\1+', r'\1', s).replace('j', 'g') for s in (bn, en))
    return difflib.SequenceMatcher(None, bn, en, False).ratio() >= 0.7


def _choose(rows):
    """{bengali: (english, qid)}. Of several people behind one Bengali name the
    highest-ranked wins, among those whose English name sounds like it."""
    by_bn = {}
    for bn, qid, en, rank in rows:
        en = re.sub(r'\s*\([^)]*\)', '', en).strip()      # "Mozammel Haque (NAP politician)"
        if _sounds_alike(bn, en):
            by_bn.setdefault(bn, []).append((rank, en, qid))
    return {bn: max(c)[1:] for bn, c in by_bn.items()}


def _candidates(text):
    """{key: [(start, end)]} for every 2–5 word window, plus suffix-stripped
    variants whose span stops before the suffix. Windows never cross
    punctuation: the key must be exactly the text it spans."""
    tokens = [(m.start(), m.end()) for m in _TOKEN.finditer(text)]
    out = {}
    for i in range(len(tokens)):
        for n in range(MIN_WORDS, MAX_WORDS + 1):
            if i + n > len(tokens):
                break
            start, end = tokens[i][0], tokens[i + n - 1][1]
            words = [text[s:e] for s, e in tokens[i:i + n]]
            key = ' '.join(words)
            if text[start:end] != key:
                break               # punctuation or odd spacing inside
            out.setdefault(key, []).append((start, end))
            for suf in SUFFIXES:
                last = words[-1]
                if last.endswith(suf) and len(last) > len(suf):
                    stem = ' '.join(words[:-1] + [last[:-len(suf)]])
                    out.setdefault(stem, []).append((start, end - len(suf)))
    return out


def resolve_names(text, timeout=None):
    """Return (text with names replaced, [(bengali, english, qid), ...]).

    `timeout` (seconds) caps the replica connection for callers that can't
    wait, like the panel rendering a page; the bot takes the defaults.
    """
    global _disabled_logged
    if not text:
        return text, []
    text = unicodedata.normalize('NFC', text)   # Wikidata stores NFC
    cands = _candidates(text)
    if not cands:
        return text, []

    if 'TOOL_REPLICA_USER' not in os.environ:
        if not _disabled_logged:
            logger.warning("Wikidata name resolution off: no replica credentials in the environment")
            _disabled_logged = True
        return text, []
    _local.timeout = timeout
    try:
        names = _choose(_lookup(cands))
    except Exception as e:
        logger.warning(f"Wikidata name resolution skipped: {e}")
        _local.conns = {}
        return text, []

    # Longest span first; drop anything overlapping a span already taken.
    spans = sorted(((s, e, bn) for bn in names for s, e in cands[bn]),
                   key=lambda t: (t[0] - t[1], t[0]))
    taken, matches = [], []
    for s, e, bn in spans:
        if all(e <= ts or s >= te for ts, te, _ in taken):
            taken.append((s, e, bn))
    for s, e, bn in sorted(taken, reverse=True):
        en, qid = names[bn]
        text = text[:s] + en + text[e:]
        matches.append((bn, en, qid))
    return text, matches[::-1]
