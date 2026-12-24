"""Translates the captions in redo.json again, with the bot's own names list, Wikidata
lookup and models. Runs inside the bot's image; saves nothing to Commons.
Results go to translations.jsonl, to be read before fix_english.py uses them."""
import concurrent.futures as cf
import json
import os
import re
import sys

DATA = os.environ['PID_URLS_DATA']
os.chdir('/workspace')
sys.path[:0] = ['/workspace', os.path.dirname(os.path.abspath(__file__))]
from google import genai                                    # noqa: E402
from google.cloud import translate_v2                       # noqa: E402
import config                                               # noqa: E402
import credentials                                          # noqa: E402
import english                                              # noqa: E402
import rule                                                 # noqa: E402
from src import translator                                  # noqa: E402
from src.name_resolver import resolve_names                 # noqa: E402

config.TRANSLATION_PROMPT = config.TRANSLATION_PROMPT.replace('Text: "', (
    'The text was scanned: part of a date or a word may have slipped to the very end, so put it back where it '
    'belongs, and leave out stray letters that mean nothing. Write complete sentences ending in a full stop. Text: "'))


def faults(bn, en):
    out = []
    if translator.contains_bengali(en):
        out.append('Bangla left')
    if not re.search(r'[.!?]["”\')\]]*$', en):
        out.append('no full stop')
    if en.count('(') != en.count(')'):
        out.append('brackets')
    if '**' in en or len(en.split()) < 0.7 * len(bn.split()):
        out.append('short or marked up')
    return out


def one(item):
    i, rec = item
    bn = rule.clean_bn(rec['bn'])
    text, _ = resolve_names(translator.apply_translation_replacements(bn, NAMES))
    for _ in range(3):
        en, status = translator.translate_text(FREE, PAID, GOOGLE, text, i)
        en = english.tidy(bn, rule.clean_en(re.sub(r'\s+', ' ', en).strip()))
        bad = faults(bn, en) if status == 'Success' else [status]
        if not bad:
            break
    return {'pageid': int(i), 'why': rec['why'], 'title': rec['title'], 'bn': bn, 'en': en, 'faults': bad}


if __name__ == '__main__':
    NAMES = translator.load_translation_replacements()
    credentials.load_credentials()
    credentials.setup_credentials()
    FREE = genai.Client(api_key=credentials.load_gemini_api_key())
    PAID = genai.Client(vertexai=True, project=credentials._google_credentials['project_id'], location=config.VERTEX_LOCATION)
    GOOGLE = translate_v2.Client()
    path = os.path.join(DATA, 'translations.jsonl')
    done = set()
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            done = {json.loads(line)['pageid'] for line in f}
    with open(os.path.join(DATA, 'redo.json'), encoding='utf-8') as f:
        todo = [(i, r) for i, r in json.load(f).items() if int(i) not in done]
    with open(path, 'a', encoding='utf-8') as out, cf.ThreadPoolExecutor(6) as pool:
        for rec in pool.map(one, todo):
            out.write(json.dumps(rec, ensure_ascii=False) + '\n')
            out.flush()
    print('finished', len(todo), flush=True)
