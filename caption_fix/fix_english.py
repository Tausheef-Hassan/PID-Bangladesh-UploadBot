"""Repairs the English captions on Commons, one edit per page.

  python fix_english.py            reports what it would change
  python fix_english.py --live     saves

In PID_URLS_DATA: ids.json (page ids), and optionally new_captions.json, checked
captions as {page id: {"en": ..., "bn": ... (only when the Bangla is replaced too)}}.
Every page is read fresh. A second copy, or the watchdog, goes on from edits.jsonl.
"""
import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), 'url_update')]
import english                                         # noqa: E402
import pid_urls as base                                # noqa: E402 - lock, log and file helpers
import rule                                            # noqa: E402

NOTICE = '{{Auto-translated PID English description}}'
SPELL = 'Bot: corrected the spelling of names in the English caption'
AGAIN = 'Bot: replaced an incomplete or faulty English caption with a new machine translation'


def put(text, lang, value):
    span = rule.value_span(text, lang)
    return text[:span[0]] + value + text[span[1]:]


def repair(text, new=None):
    """(new wikitext, summary); the text comes back unchanged when nothing is wrong."""
    bn, en = rule.value_span(text, 'bn'), rule.value_span(text, 'en')
    if new:
        old_en = text[en[0]:en[1]] if en else ''
        old_bn = text[bn[0]:bn[1]] if bn else ''
        bangla = new.get('bn') or (old_en.strip() if not bn and re.search('[\u0980-\u09ff]', old_en) else '')
        if not en and not bn:
            return text, ''
        value = new['en'] + NOTICE if new.get('en') else english.tidy(new.get('bn') or old_bn, old_en)
        if en:
            text = put(text, 'en', value)
        else:
            k = rule.value_span(text, 'bn')[1] + 2
            text = text[:k] + '{{en|1=' + value + '}}' + text[k:]
        if bangla and bn:
            text = put(text, 'bn', bangla)
        elif bangla:
            text = re.sub(r'(?=\{\{\s*en\s*\|)', lambda _: '{{bn|1=' + bangla + '}}', text, count=1)
        if not new.get('en'):
            return text, 'Bot: added the Bangla caption printed on the photo'
        return text, AGAIN if old_en.strip() else 'Bot: added a machine-translated English caption'
    if not en or not bn:
        return text, ''
    old = text[en[0]:en[1]]
    value = english.tidy(text[bn[0]:bn[1]], old)
    return (put(text, 'en', value), SPELL) if value != old else (text, '')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--live', action='store_true')
    ap.add_argument('--limit', type=int)
    args = ap.parse_args()
    if not base.take_lock():
        base.log('Another copy is running. Nothing to do.')
        return
    try:
        run(args.live, args.limit)
    finally:
        base._stop.set()
        time.sleep(1)
        if os.path.exists(base.path('url.lock')):
            os.remove(base.path('url.lock'))


def run(live, limit):
    name = 'edits.jsonl' if live else 'edits_dry.jsonl'
    if not live and os.path.exists(base.path(name)):
        os.remove(base.path(name))
    done = {r['pageid'] for r in base.read_jsonl(name) if r['status'] != 'error'}
    with open(base.path('new_captions.json'), encoding='utf-8') as f:
        captions = {int(k): v for k, v in json.load(f).items()}
    with open(base.path('ids.json')) as f:
        todo = [i for i in dict.fromkeys(list(captions) + json.load(f)) if i not in done][:limit]
    base.log(f'English captions ({"LIVE" if live else "report only"}): {len(todo)} pages')
    if not todo:
        return
    os.environ.setdefault('PYWIKIBOT_DIR', base.DATA_DIR)
    import pywikibot
    from pywikibot import config as pwb
    pwb.put_throttle, pwb.maxlag = 1.0, 0
    site = pywikibot.Site('commons', 'commons')
    site.login()
    counts, in_a_row = defaultdict(int), 0
    for k in range(0, len(todo), 50):
        ids = todo[k:k + 50]
        pages = {p.pageid: p for p in site.load_pages_from_pageids(ids)}
        for i in ids:
            page, rec = pages.get(i), {'pageid': i, 'status': 'page_gone'}
            if page is not None and page.exists():
                old = page.text
                new, why = repair(old, captions.get(i))
                rec.update(title=page.title(), why=why, status='would_edit' if new != old else 'unchanged')
                if new != old:
                    rec['before'], rec['after'] = old, new
                    if live:
                        try:
                            page.text = new
                            page.save(summary=why, minor=why == SPELL, bot=True, quiet=True)
                            rec['status'] = 'edited'
                        except Exception as e:         # noqa: BLE001 - logged, retried next run
                            rec.update(status='error', error=repr(e)[:300])
            base.append_jsonl(name, [rec])
            base.beat()
            counts[rec['status']] += 1
            in_a_row = in_a_row + 1 if rec['status'] == 'error' else 0
            if in_a_row >= 20:
                raise RuntimeError('20 edits failed in a row, last: ' + rec['error'])
        if (k // 50) % 4 == 3 or k + 50 >= len(todo):
            base.log(f'English captions {k + len(ids)}/{len(todo)}: {dict(counts)}')


if __name__ == '__main__':
    main()
