import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rule as R

AUTO = '{{Auto-translated PID English description}}'
PAGE = ('=={{int:filedesc}}==\n{{Information\n |description = {{bn|1=%s}}{{en|1=%s' + AUTO + '}}\n'
        ' |date = {{Date-PID|2024-01-01}}\n |source = {{Source-PID | url=https://o/x-PID.jpg}}\n'
        ' |author = {{Institution:Press Information Department}}\n}}\n{{PD-BDGov-PID}}\n[[Category:A -PID]]\n')


class English(unittest.TestCase):
    def cut(self, s, want):
        self.assertEqual(R.clean_en(s), want)
        self.assertEqual(R.clean_en(s + AUTO), want + AUTO)
        self.assertEqual(R.clean_en(want), want)

    def test_signatures(self):
        for end in (' - PID', '-PID', ' —PID.', ' (PID)', ' PID.', ' (Source: PID)', ' Photo: PID.', ' -pid.', ' - P.I.D.',
                    ' -PID (Press Information Department).', ' (PID 23)', ' - PID. - PID', ' Photo by PID', ' - PID Speech.'):
            with self.subTest(end):
                self.cut('He spoke in Dhaka (Monday, 4 March 2024).' + end, 'He spoke in Dhaka (Monday, 4 March 2024).')

    def test_credit_sentences(self):
        for end in (' The image is courtesy of PID.', ' This information was provided by PID.', ', according to PID.', ', as reported by PID',
                    ' This information was released by the Press Information Department (PID).', ' PID provided this information.',
                    ' The event was organized by PID.', ' The source of this information is PID.',
                    ' This information is sourced from PID (likely referring to the Press Information Department).'):
            with self.subTest(end):
                self.assertIn(R.clean_en('He spoke in Dhaka.' + end), ('He spoke in Dhaka.', 'He spoke in Dhaka..'[:-1]))
        self.assertEqual(R.clean_en('He spoke. This event was reported by PID. She sang.'), 'He spoke. She sang.')

    def test_real_mentions_stay(self):
        for s in ('He briefed journalists at the PID Media Centre in Dhaka.', 'The event was organized by MANAS and PID.',
                  'The event took place at the Press Information Department (PID) conference room.', 'He met officials of the PID.',
                  'The event was held at PID.', 'He visited the Press Information Department.', 'He gave them a PID (Press Information Department) album.',
                  'The Rapid Action Battalion (RAB) marked its day.'):
            with self.subTest(s):
                self.assertEqual(R.clean_en(s), s)
        s = 'A workshop took place. The event was organized by PID.'
        self.assertEqual(R.clean_en(s, pid_ran_it=True), s)


class Bangla(unittest.TestCase):
    def test_signatures(self):
        t = 'তিনি বক্তৃতা করেন (সোমবার, ৪ মার্চ ২০২৪)।'
        for end in ('-পিআইডি', ' পিআইডি', '- পিআইডি', ' - পিআইডি ,', '-PID', ' -পিআইতি', ' ছবি : পিআইডি', '-পিআইডি ৩২', '- পিআইডি।-পিআইডি'):
            with self.subTest(end):
                self.assertEqual(R.clean_bn(t + end), t)
        self.assertEqual(R.clean_bn(t + '-পিআইডি He spoke in Dhaka.-PID'), t + ' He spoke in Dhaka.')

    def test_real_mentions_stay(self):
        for s in ("পিআইডি'র ফটো অ্যালবাম উপহার দেন।", 'তথ্য অধিদফতর (পিআইডি) এর অ্যালবাম হস্তান্তর করেন।', 'সিআইডি প্রধান বক্তৃতা করেন।'):
            with self.subTest(s):
                self.assertEqual(R.clean_bn(s), s)


class Page(unittest.TestCase):
    def test_only_the_captions_change(self):
        new, ch = R.clean_page(PAGE % ('তিনি বক্তৃতা করেন।-পিআইডি', 'He spoke. - PID'))
        self.assertEqual(new, PAGE % ('তিনি বক্তৃতা করেন।', 'He spoke.'))
        self.assertEqual([c[0] for c in ch], ['bn', 'en'])
        self.assertEqual(R.clean_page(new), (new, []))

    def test_a_caption_is_never_emptied(self):
        t = PAGE % ('পিআইডি', 'PID')
        self.assertEqual(R.clean_page(t), (t, []))


if __name__ == '__main__':
    unittest.main()
