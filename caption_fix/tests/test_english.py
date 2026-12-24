import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), os.path.join(os.path.dirname(os.path.dirname(HERE)), 'url_update')]
import english as E
import fix_english as F

N = F.NOTICE
PAGE = '=={{int:filedesc}}==\n{{Information\n |description = %s\n |source = {{Source-PID | url=https://o/Junaid.jpg}}\n}}\n'


class Spelling(unittest.TestCase):
    def test_only_when_the_bangla_names_the_person(self):
        self.assertEqual(E.spell('জুনাইদ আহমেদ পলকের সাথে', 'met Junaid Ahmed Palak.'), 'met Zunaid Ahmed Palak.')
        self.assertEqual(E.spell('জুনাইদ আহমেদ', 'met Junaid Ahmed.'), 'met Junaid Ahmed.')
        self.assertEqual(E.spell('শারমীন এস মুরশিদ', 'Sharmin S Murshid, Adviser'), 'Sharmeen S. Murshid, Adviser')

    def test_links_to_other_files_stay(self):
        s = 'Cropped from File:Tareque Rahman 2026.jpg'
        self.assertEqual(E.spell('তারেক রহমান', s), s)

    def test_scraps_go_and_the_notice_stays(self):
        self.assertEqual(E.tidy('ক', 'He spoke in Dhaka. -PIV' + N), 'He spoke in Dhaka.' + N)
        self.assertEqual(E.tidy('ক', 'He spoke (Monday, 2 May 2022). -' + N), 'He spoke (Monday, 2 May 2022).' + N)
        self.assertEqual(E.tidy('ক', 'He met the head of the PTI.' + N), 'He met the head of the PTI.' + N)


class Page(unittest.TestCase):
    def test_new_caption(self):
        old = PAGE % ('{{bn|1=ক খ}}{{en|1=Cut off at the' + N + '}}')
        self.assertEqual(F.repair(old, {'en': 'Whole.'})[0], PAGE % ('{{bn|1=ক খ}}{{en|1=Whole.' + N + '}}'))

    def test_missing_english_is_added(self):
        self.assertEqual(F.repair(PAGE % '{{bn|1=ক খ}}', {'en': 'A B.'})[0], PAGE % ('{{bn|1=ক খ}}{{en|1=A B.' + N + '}}'))

    def test_bangla_in_the_english_field_moves(self):
        self.assertEqual(F.repair(PAGE % '{{en|1=ক খ}}', {'en': 'A B.'})[0], PAGE % ('{{bn|1=ক খ}}{{en|1=A B.' + N + '}}'))

    def test_bangla_alone_is_added(self):
        old = PAGE % ('{{en|1=A B.' + N + '}}')
        self.assertEqual(F.repair(old, {'bn': 'ক খ'})[0], PAGE % ('{{bn|1=ক খ}}{{en|1=A B.' + N + '}}'))

    def test_nothing_wrong_nothing_changed(self):
        old = PAGE % ('{{bn|1=ক খ}}{{en|1=A B.' + N + '}}')
        self.assertEqual(F.repair(old), (old, ''))


if __name__ == '__main__':
    unittest.main()
