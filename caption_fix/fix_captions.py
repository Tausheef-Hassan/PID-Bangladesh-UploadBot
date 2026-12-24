"""Removes PID's own credit from the end of captions on Commons ("-PID", "-পিআইডি",
"This information was provided by PID.").

  python fix_captions.py                 reports what it would change
  python fix_captions.py --live          saves

Needs ids.json (page ids to look at) in PID_URLS_DATA. Every page is read fresh, so
nothing edited in the meantime is lost. A second copy, or the hourly watchdog, goes
on from edits.jsonl. The rule itself is in rule.py.
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), 'url_update')]
import pid_urls as base                                # noqa: E402 - lock, log and file helpers
import rule                                            # noqa: E402

SUMMARY = 'Bot: removed the photo agency credit (PID) from the end of the caption; the source is in {{Source-PID}}'


def fix(live, limit):
    name = 'edits.jsonl' if live else 'edits_dry.jsonl'
    if not live and os.path.exists(base.path(name)):
        os.remove(base.path(name))
    done = {r['pageid'] for r in base.read_jsonl(name) if r['status'] != 'error'}
    with open(base.path('ids.json')) as f:
        todo = [i for i in json.load(f) if i not in done][:limit]
    base.log(f'captions ({"LIVE" if live else "report only"}): {len(todo)} pages')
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
            page = pages.get(i)
            rec = {'pageid': i, 'status': 'page_gone'}
            if page is not None and page.exists():
                new, changes = rule.clean_page(page.text)
                rec.update(title=page.title(), changes=changes, status='would_edit' if changes else 'unchanged')
                if changes and live:
                    try:
                        page.text = new
                        page.save(summary=SUMMARY, minor=True, bot=True, quiet=True)
                        rec['status'] = 'edited'
                    except Exception as e:             # noqa: BLE001 - logged, retried next run
                        rec.update(status='error', error=repr(e)[:300])
            base.append_jsonl(name, [rec])
            base.beat()
            counts[rec['status']] += 1
            in_a_row = in_a_row + 1 if rec['status'] == 'error' else 0
            if in_a_row >= 20:
                raise RuntimeError('20 edits failed in a row, last: ' + rec['error'])
        if (k // 50) % 4 == 3 or k + 50 >= len(todo):
            base.log(f'captions {k + len(ids)}/{len(todo)}: {dict(counts)}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--live', action='store_true')
    ap.add_argument('--limit', type=int)
    args = ap.parse_args()
    if not base.take_lock():
        base.log('Another copy is running. Nothing to do.')
        return
    try:
        fix(args.live, args.limit)
    finally:
        base._stop.set()
        time.sleep(1)
        if os.path.exists(base.path('url.lock')):
            os.remove(base.path('url.lock'))


if __name__ == '__main__':
    main()
