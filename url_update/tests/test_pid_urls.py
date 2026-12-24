import hashlib, io, json, os, sys, tempfile, unittest
from datetime import datetime
os.environ.setdefault('PID_URLS_DATA', tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import numpy as np
from PIL import Image
import pid_urls as P

OLD = 'http://pressinform.gov.bd/sites/default/files/files/x/daily_photo/a/2023-09-04-13-53-ab.jpg'
NEW, PAGE = 'https://objectstorage.example/o/2024/12/n.jpg', 'https://pressinform.gov.bd/pages/daily-photos/1-a-b'
CH = {P.norm(OLD): (NEW, PAGE), P.norm(NEW): (NEW, PAGE)}
WANT = '{{Source-PID | url=%s | 2=%s}}' % (NEW, PAGE)


def photo(w=640, h=480, seed=1):
    r = np.random.default_rng(seed)
    a = np.kron(r.integers(0, 255, (h // 16, w // 16, 3)), np.ones((16, 16, 1))).astype('uint8')
    a[int(h * .75):] = 255
    b = io.BytesIO(); Image.fromarray(a).save(b, 'JPEG', quality=90); return b.getvalue()


def upload(raw, x=0, y=0, w=None, h=350, q=95):
    a, _, _ = P.decode(raw)
    b = io.BytesIO(); Image.fromarray(a[y:y + h, x:x + (w or a.shape[1])]).save(b, 'JPEG', quality=q); return b.getvalue()


def rec(i, data, date='2023-09-04T19:53:00', url=OLD, more=()):
    vs = [data, *more]
    return dict(pageid=i, title=f'File:{i}.jpg', url=url, page='', date=date,
                versions=[[hashlib.sha1(v).hexdigest(), *Image.open(io.BytesIO(v)).size] for v in vs])


class Source(unittest.TestCase):
    def test_forms(self):
        for t in ('{{Source-PID | url=%s}}', '{{Source-PID|%s}}', '{{source-PID|1=%s}}', '{{Source-PID|url= %s |2=}}'):
            self.assertEqual(P.update_source('a ' + t % OLD + ' b', CH)[0], 'a ' + WANT + ' b')

    def test_https_portal_and_space_are_the_same_photo(self):
        self.assertEqual(P.norm(OLD), P.norm(OLD.replace('http://pressinform.', 'https://pressinform.portal.')))
        self.assertEqual(P.norm('http://a/b c.jpg'), P.norm('https://a/b%20c.jpg'))

    def test_current_url_only_gains_page_and_is_stable(self):
        once, ch = P.update_source('{{Source-PID | url=%s}}' % NEW, CH)
        self.assertEqual(once, WANT); self.assertEqual(P.update_source(once, CH), (WANT, []))

    def test_bangla_page_address_survives_saving(self):
        import unicodedata
        from urllib.parse import unquote
        page = 'https://pressinform.gov.bd/pages/daily-photos/\u09ea-\u09ab\u09c7\u09ac\u09cd\u09b0\u09c1\u09df\u09be\u09b0\u09bf-x'
        saved = unicodedata.normalize('NFC', page)
        self.assertNotEqual(saved, page)
        ch = {P.norm(NEW): (NEW, page)}
        for before in ('{{Source-PID | url=%s}}' % NEW, '{{Source-PID | url=%s | 2=%s}}' % (NEW, saved)):
            t, done = P.update_source(before, ch)
            self.assertEqual((len(done), unicodedata.normalize('NFC', t)), (1, t))
            self.assertEqual(unquote(P.source_params(P.SOURCE.search(t)[1])[1]), page)
            self.assertEqual(P.update_source(t, ch), (t, []))
        for pasted in (page, saved, P.wiki_url(page)):
            line = '* [[:File:A.jpg]] | old: %s | page: %s' % (OLD, pasted)
            self.assertEqual(P.parse_volunteer_page(line, {page: NEW}), ({P.norm(OLD): (NEW, page)}, []))

    def test_unknown_or_empty_untouched(self):
        for t in ('{{Source-PID | url=http://other/x.jpg}}', '{{Source-PID|}}', 'none'):
            self.assertEqual(P.update_source(t, CH), (t, []))

    def test_only_source_changes(self):
        t = '{{Information\n |date = {{Date-PID|2023-09-04 19:53:15}}\n |source = {{Source-PID | url=%s}}\n}}\n[[Category:X]]' % OLD
        self.assertEqual(P.update_source(t, CH)[0], t.replace('{{Source-PID | url=%s}}' % OLD, WANT))


class Dates(unittest.TestCase):
    def test_page(self):
        self.assertEqual(P.page_date('<p>বুধবার, ৭ ডিসেম্বর, ২০২২ এ ১২:৪৮ AM</p>'), datetime(2022, 12, 7, 0, 48))
        self.assertEqual(P.page_date('২২ ফেব্রুয়ারী, ২০২৬ এ ০২:৩৮ PM'), datetime(2026, 2, 22, 14, 38))
        self.assertIsNone(P.page_date('nothing'))

    def test_module(self):
        self.assertEqual(P.module_date('2023-09-04 07:53:15 pm'), datetime(2023, 9, 4, 19, 53))
        self.assertEqual(P.module_date('2023-09-04 12:01:15 am'), datetime(2023, 9, 4, 0, 1))
        self.assertEqual(P.module_date('2026-05-17 15:31:00'), datetime(2026, 5, 17, 15, 31))


class Match(unittest.TestCase):
    when = datetime(2023, 9, 4, 19, 53)

    def hits(self, raw, *files):
        return sorted(h['pageid'] for h in P.exact_match(raw, self.when, P.Candidates(files)))

    def test_exact_any_height_and_quality(self):
        raw = photo()
        for h in (200, 351, 480):
            for q in (95, 100):
                self.assertEqual(self.hits(raw, rec(1, upload(raw, h=h, q=q)), rec(2, upload(photo(seed=2)))), [1])

    def test_other_photo_never_matches(self):
        self.assertEqual(self.hits(photo(), rec(2, upload(photo(seed=2)))), [])

    def test_overwritten_by_volunteer_uses_older_version(self):
        raw = photo(); self.assertEqual(self.hits(raw, rec(1, upload(raw, x=50, w=300, h=200), more=[upload(raw)])), [1])

    def test_date_a_day_off_still_found(self):
        raw = photo(); self.assertEqual(self.hits(raw, rec(1, upload(raw), date='2023-09-03T20:00:00')), [1])

    def test_side_crop_located_and_proved(self):
        raw = photo(); up = upload(raw, x=37, w=560, h=350); a, ex, f = P.decode(raw)
        self.assertEqual(self.hits(raw, rec(1, up)), [])
        th = np.array(Image.open(io.BytesIO(up)).convert('RGB').resize((280, 175), Image.LANCZOS))
        s, x, y = P.locate(a, th, 560)
        self.assertGreater(s, P.VISUAL_MIN)
        self.assertTrue(P.exact_at(a, ex, f, hashlib.sha1(up).hexdigest(), 560, 350, x, y))
        b, _, _ = P.decode(photo(seed=5)); self.assertLess(P.locate(b, th, 560)[0], .9)


class Photos(unittest.TestCase):
    def test_old_photos_are_dropped(self):
        got = []

        def fetch(u):
            got.append(u)
            return np.zeros((100, 100, 3), 'uint8'), None, 'JPEG'
        c = P.PhotoCache(limit=70_000, fetch=fetch)
        for u in 'abacd':
            c.get(u)
        self.assertEqual((got, list(c.held)), (list('abcd'), ['c', 'd']))
        self.assertEqual(len(P.PhotoCache(limit=1, fetch=fetch).get('big')), 3)     # one photo always fits


class Chart(unittest.TestCase):
    def build(self, vol={}, matches=None):
        f = [dict(pageid=1, title='File:A.jpg', url=OLD, date='2023-09-04T19:53:00'),
             dict(pageid=2, title='File:A (cropped).jpg', url=OLD.replace('http:', 'https:'), date='2023-09-04T19:53:00')]
        m = matches if matches is not None else [
            dict(status='exact', old=[OLD], date='2023-09-06T01:53:00', img='late', page='p2'),
            dict(status='exact', old=[OLD], date='2023-09-05T01:53:00', img=NEW, page=PAGE)]
        return P.build_chart([], f, m, [], vol)

    def test_crop_shares_row_and_nearest_posting_wins(self):
        r, = self.build(); self.assertEqual((r['new_url'], r['page_url'], len(r['files'])), (NEW, PAGE, 2))

    def test_volunteer_roundtrip(self):
        line = '* [[:File:A.jpg]] | date: 2023-09-04 | old: %s | suggestion: https://s | page: ' % OLD
        self.assertEqual(P.parse_volunteer_page(line + '\n* [[:File:B.jpg]] | old: http://b | page: \n', {PAGE: NEW}), ({}, []))
        good, bad = P.parse_volunteer_page(line + PAGE + '\n* [[:File:B.jpg]] | old: http://b | page: https://evil.example/x', {PAGE: NEW})
        self.assertEqual((good, bad), ({P.norm(OLD): (NEW, PAGE)}, [('File:B.jpg', 'https://evil.example/x')]))
        self.assertEqual(self.build(good, [])[0]['how'], 'volunteer')


class Found(unittest.TestCase):
    def test_leftovers_found_separately(self):
        gone = NEW.replace('.jpg', '-gone.jpg')
        files = [{'pageid': 1, 'title': 'File:A.jpg', 'url': OLD, 'date': '2020-01-01T10:00:00'},
                 {'pageid': 2, 'title': 'File:B.jpg', 'url': gone, 'date': None},
                 {'pageid': 3, 'title': 'File:C.jpg', 'url': NEW, 'date': None}]
        found = [{'old': u, 'img': NEW, 'page': 'https://p/1', 'how': 'visual'} for u in (OLD, gone)]
        chart = P.build_chart([], files, [], [], {}, found)
        self.assertEqual({(r['old_url'], r['new_url'], r['how']) for r in chart}, {(OLD, NEW, 'visual'), (gone, NEW, 'visual')})
        chart = P.build_chart([], files, [], [], {P.norm(OLD): ('https://o/v.jpg', 'https://p/2')}, found)
        self.assertIn(('https://o/v.jpg', 'volunteer'), {(r['new_url'], r['how']) for r in chart})      # a person wins


class Settled(unittest.TestCase):
    def test_waits_until_every_possible_photo_was_seen(self):
        s = P.settled_after([{'date': '2023-09-10T06:00:00'}, {'date': None}, {'date': '2023-09-08T06:00:00'}])
        self.assertEqual(s, '2023-09-09T13:00:00')
        self.assertEqual(P.settled_after([]), '9999')


class LiveRun(unittest.TestCase):
    def test_edits_during_matching_and_survives_trouble(self):
        import argparse, time
        from unittest import mock
        calls = []

        def edit(args, settled=None, failed=None, stop=None):
            calls.append(settled)
        with mock.patch.multiple(P, stage_chart=lambda a: None, stage_edit=edit, stage_match=lambda a: time.sleep(.3),
                                 read_jsonl=lambda n: []):
            P.match_and_edit(argparse.Namespace(live=True))
        self.assertEqual(calls, ['9999'])
        with mock.patch.multiple(P, stage_chart=mock.Mock(side_effect=RuntimeError('x')), stage_edit=edit,
                                 stage_match=lambda a: time.sleep(.2)):
            P.match_and_edit(argparse.Namespace(live=True))


class State(unittest.TestCase):
    def test_torn_line_is_skipped_and_next_write_is_clean(self):
        open(P.path('t.jsonl'), 'w').write('{"a":1}\n{"a":')
        P.append_jsonl('t.jsonl', [{'a': 2}]); self.assertEqual(P.read_jsonl('t.jsonl'), [{'a': 1}, {'a': 2}])

    def test_lock(self):
        import time
        from unittest import mock
        with mock.patch.multiple(P, BEAT_EVERY=.1):
            self.assertTrue(P.take_lock())
            self.assertFalse(P.take_lock())                      # alive: the lock moves
            P._stop.set(); time.sleep(.3)                        # killed a moment ago: it does not
            self.assertLess(time.time() - P.read_lock()['beat'], 5)
            with mock.patch.object(P.time, 'time', side_effect=lambda t=time.time, c=[0]: (c.__setitem__(0, c[0] + 2), t() + c[0])[1]):
                self.assertTrue(P.take_lock())
            P._stop.set(); time.sleep(.3); os.remove(P.path('url.lock'))

    def test_low_memory_restarts_cleanly(self):
        import argparse
        from unittest import mock
        seen = []

        def edit(args, settled=None, failed=None, stop=None):
            seen.append(stop.wait(5))
        with mock.patch.multiple(P, stage_chart=lambda a: None, stage_edit=edit, read_jsonl=lambda n: [],
                                 stage_match=mock.Mock(side_effect=P.Restart)):
            with self.assertRaises(P.Restart):
                P.match_and_edit(argparse.Namespace(live=True))
        self.assertEqual(seen, [True])


if __name__ == '__main__':
    unittest.main()
