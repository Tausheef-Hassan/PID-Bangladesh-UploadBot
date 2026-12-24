"""Takes PID's own signature ("-PID", "-পিআইডি", "(Source: PID)") off the end of captions."""
import re

# ── finding the caption in the wikitext ──

def value_span(text, lang):
    """(start, end) of the text in {{bn|1=...}} or {{en|1=...}}, or None."""
    m = re.search(r'\{\{\s*' + lang + r'\s*\|\s*(?:1\s*=)?', text)
    if not m:
        return None
    k, depth = m.end(), 0
    while k < len(text):
        if text.startswith('{{', k):
            depth, k = depth + 1, k + 2
        elif text.startswith('}}', k):
            if not depth:
                return m.end(), k
            depth, k = depth - 1, k + 2
        else:
            k += 1
    return None

# ── English ──

_P = r'(?:P\.? ?I\.? ?D\b\.?|(?:Press|Public|Primary|Photo|Prime|Police) Information (?:Department|Division|Directorate|Desk)\b|Photo Identification Division\b)'
PID = r"(?:the )?(?:Bangladesh(?:'s)? )?" + _P + r'(?:,? ?[(\[]?' + _P + r'[)\]]?)?(?:,? (?:of )?Bangladesh)?'
JUNK = r'(?:[ ,-]*\(?(?:\d{1,4}|photo|[A-Z][a-z]{2,8}day)\)?,?){0,2}'     # scanned scraps: "PID 23", "PID 7, Friday"
END = r'[\s.,;:।)\]"”\'’=-]*$'
SIGN = [
    r'\s*[(\[]?\s*\b(?:source|photo|photos|image|picture|credit|courtesy|photo credit|photo courtesy|photo source)\s*:\s*' + PID + JUNK + END,
    r'(?:(?<=[.!?।)"”])\s*|\s*[(\[])(?:source|photo|image|picture|credit|courtesy|photo credit|photo courtesy)\s*(?:by|of|-|–|—)\s*' + PID + JUNK + END,
    r'\s*(?:[-–—/]+)\s*(?:photo\s*(?:by|:)?\s*)?' + PID + JUNK + END,
    r'(?<=[.!?।)"”])\s*[-–—]+\s*' + _P + r'[ =-]{1,4}[A-Za-z]{1,12}' + END,
    r'(?<=[.!?।"”])\s*[(\[]?' + PID + JUNK + END,
    r'(?<=\))\s*[(\[]?' + PID + JUNK + END,
    r'(?<!PID)(?<!Department)(?<!\bthe)(?<!\bby)\s+[(\[]' + PID + JUNK + END,
]
SIGN = [re.compile(p, re.I) for p in SIGN]
_NOUN = r'(?:information|details|photo|photos|photograph|image|picture|event|speech|source|conference|meeting|briefing|discussion|program|programme|release|report|news|announcement|statement|celebration|visit|signing|ceremony|activity|update|caption|initiative|inauguration|occasion|gathering|session|interview|workshop|seminar)'
_SUBJ = r'(?:(?:this|the|these) (?:[a-z]+ ){0,2}?' + _NOUN + r'\b|this|it)'
_VERB = r'(?:provided|documented|captured|photographed|disseminated|released|sourced|announced|confirmed|covered|reported|stated|supplied|issued|shared|published|comes|came|originates|taken|given|obtained|conveyed|communicated|credited|courtesy|recorded|noted|is|was|according)'
_RAN = r'(?:organi[sz]ed|convened|facilitated|hosted|arranged|conducted|held|coordinated|initiated)'
_AND = r'(?: \((?:likely|presumably|possibly|which)[^()]*(?:\([^()]*\))?[^()]*\))?'
# Only these words may stand between the verb and PID: "organized by MANAS and PID" is a fact, not a credit.
_BY = r'(?: (?:by|from|to|of|the|and|on|behalf|through|via|as|a|courtesy|credited|source|sourced|released|provided|issued|disseminated|published|shared|distributed|publicly|officially)){0,5}? '
_STOP = r'(?:\s*[.।]+["”]?(?=\s|$)|' + END + ')'
_AFTER = r'(?<=[.!?।)"”\'’])\s*'
_WHAT = r'(?:this|the|these) (?:[a-z]+ )?(?:information|news|details|photo|photograph|image|picture|report|event|update|meeting|statement)'
MADE_UP = [
    _AFTER + _SUBJ + r'(?: [a-z]+){0,4}? ' + _VERB + _BY + PID + _AND + _STOP,
    _AFTER + r'[(\[]?' + PID + r'[)\]]?\s+(?:has |have )?(?:provided|released|reported|issued|shared|published|disseminated|confirmed|announced|supplied|covered|documented|captured) ' + _WHAT + _STOP,
    _AFTER + r'(?:reported|provided|released|sourced|issued|information|according|courtesy)(?: (?:by|from|to|of|provided by|released by|sourced from))? ' + PID + _STOP,
    r',?\s*(?:according to|as reported by|as stated by|as per|as confirmed by|as announced by|reported by|reports|as provided by|as informed by|courtesy of)(?: an? (?:press release|press note|handout|statement|report) (?:from|by|of|issued by))? ' + PID + _AND + END,
    r',?\s*(?:according to|as per) an? ' + PID + r' (?:press )?(?:release|report|handout|statement)' + END,
]
RAN = _AFTER + _SUBJ + r'(?: [a-z]+){0,4}? ' + _RAN + _BY + PID + _AND + _STOP
MADE_UP = [re.compile(p, re.I) for p in MADE_UP]
RAN = re.compile(RAN, re.I)


def clean_en(s, pid_ran_it=False):
    """English caption without PID's signature or the sentences the translator made
    of it. `pid_ran_it`: the Bangla really names PID, so "organized by PID" stays."""
    tail = re.search(r'(?:\s*\{\{[^{}]*\}\}\s*)*\s*$', s)[0]          # {{Auto-translated ...}} stays
    body = s[:len(s) - len(tail)] if tail else s
    old = body
    for _ in range(4):
        before = body
        for p in SIGN + MADE_UP + ([] if pid_ran_it else [RAN]):
            m = p.search(body)
            if m and m.end() < len(body) and body[m.end():].strip():      # a credit sentence with more text after it
                body = body[:m.start()].rstrip() + ' ' + body[m.end():].lstrip()
            elif m and body[:m.start()].strip(' .-–—'):
                cut, body = m[0], body[:m.start()].rstrip(' \t\n-–—,;:/')
                if '"' in cut and body.count('"') % 2:
                    body += '"'
                if body.count('(') > body.count(')') and cut.count(')') > cut.count('('):
                    body += ')'                                    # the bracket closed something earlier
                if not re.search(r'[.!?।]["”\')]?$', body) and (re.search(r'\w$', body) or '.' in re.sub(r'P\.? ?I\.? ?D', '', cut)):
                    body += '.'
        if body == before:
            break
    return s if body == old else body + tail

# ── Bangla ──

_B = r'(?:পি\s?\.?\s?আই\s?\.?\s?ডি)'
B_END = r'(?:[^\u0980-\u09ffA-Za-z0-9]|৷)*$'
# Scanning errors of the signature, only accepted at the very end after a full stop, bracket or dash.
_BAD = r'(?:পি\s?\.?\s?আই\s?\.?\s?(?:ড়ি|ডী|ভি|বি|তি|টি|সি|ড|ি|ডিি)?|পিঅইডি|পিআ পআইডি|P ?I ?D|PIB)'
_LABEL = r'(?:(?:ছবি|ফটো|সূত্র|সৌজন্যে|সৌজন্য|Photo)\s*[:ঃ-]?\s*)?'
BN = [
    re.compile(r'\s*[-–—]+\s*' + _LABEL + '(?:' + _B + '|' + _BAD + r'|সিআইডি|আইডি)(?:\s+[0-9০-৯]{1,3})?' + B_END),
    re.compile(r'(?<=[।.!?)"”’])\s*[(\[]?' + _LABEL + '(?:' + _B + '|' + _BAD + r'|আইডি)(?:\s+[0-9০-৯]{1,3})?' + B_END),
    re.compile(r'\s+' + _B + B_END),
    re.compile(r'(?<=[।.!?)])\s*[-–—]+\s*P ?I ?D [A-Za-z]{1,6}' + B_END),
    re.compile(r'\s+' + r'(?:ছবি|ফটো|সূত্র|সৌজন্যে)\s*[:ঃ-]\s*' + _B + B_END),
]
BN_MID = [
    (re.compile(r'\s*[-–—]+\s*' + _B + r"(?![\u0980-\u09ff'’])[\s।.,]*(?=\S)"), ' '),
    (re.compile(r'(?<=[।)])\s*' + _B + r"(?![\u0980-\u09ff'’])[\s।.,]*(?=\S)"), ' '),
]


def clean_bn(s):
    tail = re.search(r'(?:\s*\{\{[^{}]*\}\}\s*)*\s*$', s)[0]
    body = s[:len(s) - len(tail)] if tail else s
    old = body
    for _ in range(4):
        before = body
        for p in BN:
            m = p.search(body)
            if m and body[:m.start()].strip(' ।.-–—'):
                cut, body = m[0], body[:m.start()].rstrip(' \t\n-–—,;:')
                if '"' in cut and body.count('"') % 2:
                    body += '"'
                if '।' in cut and re.search(r'[\u0980-\u09ff]$', body) and not body.endswith('।'):
                    body += '।'
        if body == before:
            break
    for p, r in BN_MID:
        body = p.sub(r, body)
    return s if body == old else body + tail


def clean_page(text):
    """(new wikitext, [(language, old caption, new caption)])"""
    changes = []
    span = value_span(text, 'bn')
    ran = bool(span and re.search('তথ্য অধিদ', text[span[0]:span[1]]))
    for lang, clean in (('bn', clean_bn), ('en', lambda s: clean_en(s, ran))):
        span = value_span(text, lang)
        if span:
            old = text[span[0]:span[1]]
            new = clean(old)
            if new != old:
                text = text[:span[0]] + new + text[span[1]:]
                changes.append((lang, old, new))
    return text, changes
