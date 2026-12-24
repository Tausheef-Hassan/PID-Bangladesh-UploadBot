"""Repairs English captions: spellings of names, typing mistakes and scraps at the end."""
import json
import os
import re
import unicodedata

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'spellings.json'), encoding='utf-8') as _f:
    _DATA = json.load(_f)
ENDINGS = 'দেরকে|দের|য়ের|য়ের|এর|ের|কে|রা|র|ও|ই|সহ'
_B = '\u0980-\u09ff'


def _loose(words):
    """'a k momen' also finds "A. K. Momen" and "A.K. Momen"."""
    return re.compile(r"(?<![A-Za-z])" + r'\.?[\s_]*'.join(
        w if len(w) == 1 else w + '(?![A-Za-z])' for w in words.split()) + r"(?![A-Za-z])", re.I)


NAMES = [(bn, re.compile(rf'(?<![{_B}]){re.escape(bn)}(?=(?:{ENDINGS})?(?![{_B}]))'), en, [_loose(w) for w in wrong])
         for bn, en, wrong in _DATA['names']]
TYPOS = re.compile(r'\b(' + '|'.join(_DATA['typos']) + r')\b')
AUTO = re.compile(r'\s*\{\{[^{}]*\}\}\s*$')
# Scraps the scanner took from beside the caption, and what the translator left of "PID".
SCRAP = re.compile(r'(?<=[.!?)"”’\'])\s*(?:[-–—=+*,:]+|[-–—]?\s*(?:PIV|PIB|PIT|PIC|PII|PTI|PPI|PED|CID|PI|ELS|PressID|PITI))+\s*$')


def spell(bengali, english):
    """English text (a caption or a file name) with the names in `bengali` spelled right."""
    if 'file:' in english.lower():          # the name of another file must stay as it is
        return english
    bengali = unicodedata.normalize('NFC', bengali)
    for bn, name, right, wrong in NAMES:
        if bn in bengali and name.search(bengali):
            for w in wrong:
                english = w.sub(lambda m: right if not m[0].isupper() else m[0], english)
    return TYPOS.sub(lambda m: _DATA['typos'][m[1]], english)


def tidy(bengali, english):
    """A whole {{en|1=...}} value; the notice at the end stays."""
    tail = AUTO.search(english)
    tail = tail[0] if tail else ''
    body = english[:len(english) - len(tail)] if tail else english
    new = SCRAP.sub('', spell(bengali, body))
    if new.count('"') % 2 and re.search(r'[.)] "$', new):
        new = new[:-2]
    return (new if new.strip() else body) + tail
