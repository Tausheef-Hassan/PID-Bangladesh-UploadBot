"""Renames files on Commons whose name misspells a person, leaving a redirect each time.

  python rename_files.py            reports what it would do
  python rename_files.py --live     renames, but only once fix_english.py has finished

In PID_URLS_DATA: renames.json, [[page id, name now, new name, reason], ...]. CAPTIONS_DATA is
the data folder of fix_english.py. A second copy, or the watchdog, goes on from renamed.jsonl.
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(os.path.dirname(HERE), 'url_update')]
import pid_urls as base                                # noqa: E402 - lock, log and file helpers


def captions_left():
    """Pages fix_english.py has not looked at yet."""
    folder = os.environ['CAPTIONS_DATA']
    with open(os.path.join(folder, 'ids.json')) as f:
        ids = set(json.load(f))
    with open(os.path.join(folder, 'new_captions.json'), encoding='utf-8') as f:
        ids |= {int(k) for k in json.load(f)}
    with open(os.path.join(folder, 'edits.jsonl'), encoding='utf-8') as f:
        for line in f:
            try:
                ids.discard(json.loads(line)['pageid'])
            except ValueError:
                pass                                   # the line being written now
    return len(ids)


def run(live, limit):
    name = 'renamed.jsonl' if live else 'renamed_dry.jsonl'
    if not live and os.path.exists(base.path(name)):
        os.remove(base.path(name))
    done = {r['pageid'] for r in base.read_jsonl(name) if r['status'] != 'error'}
    with open(base.path('renames.json'), encoding='utf-8') as f:
        todo = [r for r in json.load(f) if r[0] not in done][:limit]
    base.log(f'renames ({"LIVE" if live else "report only"}): {len(todo)} files')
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
        rows = todo[k:k + 50]
        pages = {p.pageid: p for p in site.load_pages_from_pageids([r[0] for r in rows])}
        targets = {r[0]: pywikibot.FilePage(site, 'File:' + r[2]) for r in rows}
        list(site.preloadpages(list(targets.values())))
        for i, old, new, reason in rows:
            page, rec = pages.get(i), {'pageid': i, 'old': old, 'new': new, 'status': 'page_gone'}
            if page is not None and page.exists():
                if page.title(with_ns=False) != old:
                    rec.update(status='name_changed', now=page.title(with_ns=False))
                elif targets[i].exists():
                    rec['status'] = 'name_taken'
                elif not live:
                    rec['status'] = 'would_rename'
                else:
                    try:
                        page.move('File:' + new, reason=reason, movetalk=True, noredirect=False)
                        rec['status'] = 'renamed'
                    except Exception as e:             # noqa: BLE001 - logged, retried next run
                        rec.update(status='error', error=repr(e)[:300])
            base.append_jsonl(name, [rec])
            base.beat()
            counts[rec['status']] += 1
            in_a_row = in_a_row + 1 if rec['status'] == 'error' else 0
            if in_a_row >= 10:
                raise RuntimeError('10 renames failed in a row, last: ' + rec['error'])
        if (k // 50) % 4 == 3 or k + 50 >= len(todo):
            base.log(f'renames {k + len(rows)}/{len(todo)}: {dict(counts)}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--live', action='store_true')
    ap.add_argument('--limit', type=int)
    args = ap.parse_args()
    if args.live:
        while (left := captions_left()):
            base.log(f'Waiting: {left} captions still to be edited.')
            time.sleep(300)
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


if __name__ == '__main__':
    main()
