"""Verified post-correction of VietOCR text (T095). The text is read by the team's VietOCR only; this module never
reads an image and never invents words. It only:

  * puts back the diacritics of fixed administrative phrases (national motto, titles, "Đà Nẵng") when a run of
    words has the same letters as the phrase once marks are taken off (longer phrases allow a letter or two);
  * upper-cases a marked lower-case letter inside a capital word ("NGọC" -> "NGỌC"), never plain ASCII
    lower case, so acronyms such as "IPAs" and "NVMe" stay;
  * keeps one copy of a phrase VietOCR read again and again ("một một một một", "Bảng 2: Bảng 2:"); a word
    doubled once stays because Vietnamese reduplicates ("dần dần"), and code or numbers are never touched;
  * turns "?" around a name into curly quotes (VietOCR's vocabulary has no “ ”) and runs of dashes between
    words into one "-" .

PRODUCT_SPECIFICATION: post-processing only corrects with evidence and keeps the raw text. Callers keep
`text_raw` and store the result as `text_corrected`. Evidence (07/12/2026): on 2137 held-out lines with
hand labels (models/ocr/esp32_stage4 predictions) no line got worse; see
outputs/f03/us3_2026-12-06/BAO_CAO_SUA_CHU.md. A broader syllable-lexicon corrector made held-out text worse
and is not used.
"""
from __future__ import annotations

import re
import unicodedata

# lower case, words as written; punctuation between the words must match too
PHRASES = (
    'cộng hòa xã hội chủ nghĩa việt nam', 'độc lập - tự do - hạnh phúc', 'đại học đà nẵng',
    'thành phố đà nẵng', 'đà nẵng, ngày', 'phòng công tác sinh viên', 'kết quả học tập', 'kết quả rèn luyện',
    'hiệu trưởng', 'trưởng phòng', 'sinh viên', 'bách khoa', 'rèn luyện', 'xuất sắc', 'học bổng', 'năm học',
    'đại học', 'học tập', 'đào tạo',
)
SHORT_PHRASE = 2           # phrases of up to this many words must match letter for letter (marks aside) ...
LETTERS_PER_SLIP = 12      # ... longer ones allow one wrong letter per this many letters
_BASE = str.maketrans('đươâăêô', 'duoaaeo')
_WORD = re.compile(r'[^\W\d_]+')


def base(word: str) -> str:
    """Letters without tone or vowel marks, lower case ("Trưởng" -> "truong")."""
    decomposed = unicodedata.normalize('NFD', word.lower())
    return ''.join(c for c in decomposed if unicodedata.category(c) != 'Mn').translate(_BASE)


def _distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def _recase(source: str, word: str) -> str:
    if sum(c.isupper() for c in source) >= 2:
        return word.upper()
    if source[:1].isupper():
        return word[:1].upper() + word[1:]
    return word


_PATTERNS = [(re.findall(r'\w+', p), [g.replace(' ', '') for g in re.findall(r'[^\w]+', p)]) for p in PHRASES]


def _phrases(text: str) -> str:
    tokens = list(_WORD.finditer(text))
    replace = {}
    for words, gaps in sorted(_PATTERNS, key=lambda p: len(p[0])):        # longer phrases decide last
        n = len(words)
        target = ' '.join(base(w) for w in words)
        tolerance = 0 if n <= SHORT_PHRASE else len(target) // LETTERS_PER_SLIP
        for i in range(len(tokens) - n + 1):
            seg = tokens[i:i + n]
            if [text[seg[k].end():seg[k + 1].start()].replace(' ', '') for k in range(n - 1)] != gaps:
                continue
            found = [t.group() for t in seg]
            if any(base(f)[:1] != base(w)[:1] for f, w in zip(found, words)):
                continue
            if _distance(' '.join(base(f) for f in found), target) <= tolerance:
                for t, w in zip(seg, words):
                    replace[t.start()] = (t.end(), _recase(t.group(), w))
    for start in sorted(replace, reverse=True):
        end, word = replace[start]
        text = text[:start] + word + text[end:]
    return text


def _mixed_case(text: str) -> str:
    def fix(match):
        word = match.group()
        lower = [c for c in word if c.islower()]
        upper = sum(c.isupper() for c in word)
        if upper >= 2 and lower and upper >= len(lower) and all(ord(c) > 127 for c in lower):
            return word.upper()
        return word
    return _WORD.sub(fix, text)


def _punctuation(text: str) -> str:
    text = re.sub(r'(?<=\s)-(?:\s*[-.]\s*)*-(?=\s)', '-', text)          # "--", "- -" between words
    text = re.sub(r'(?<=\w)\s+-\s*\.\s+', ' - ', text)                   # "-." between words
    text = re.sub(r'(^|\s)\?(?=[^\W\d_])', r'\1“', text)                # "?" opening a word: a quote
    if '“' in text:
        text = re.sub(r'(?<=[^\W_])\?(?=\s|$)', '”', text, count=1)
    return text


_CODE = re.compile(r'[(){};=<>\[\]\\/*#&|_]')
MAX_PHRASE = 4             # longest repeated phrase (in words) that is collapsed


def _repeats(text: str) -> str:
    """One copy of a run of identical word groups: 3+ copies of a word, 2+ copies of a 2..4-word phrase."""
    words = text.split(' ')
    for n in range(1, MAX_PHRASE + 1):
        need = 3 if n == 1 else 2
        i = 0
        while i + n <= len(words):
            unit = words[i:i + n]
            runs = 1
            while words[i + runs * n:i + (runs + 1) * n] == unit:
                runs += 1
            ok = (runs >= need and not _CODE.search(' '.join(unit)) and any(_WORD.search(w) for w in unit)
                  and (n > 1 or len(_WORD.findall(unit[0])) and len(unit[0]) >= 2))
            if ok:
                del words[i + n:i + runs * n]
            i += n if ok else 1
    return ' '.join(words)


def correct_line(text: str) -> str:
    """The corrected text of one recognised line (NFC); unchanged when no rule applies."""
    text = unicodedata.normalize('NFC', text or '')
    return _repeats(_punctuation(_mixed_case(_phrases(text))))
