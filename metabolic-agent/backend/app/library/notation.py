"""Lossless checks on published text, separate from FTS candidate generation."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
import unicodedata

DASH = str.maketrans({c: '-' for c in '‐‑‒–—−﹣－'})
LIPID = re.compile(
    r'(?<![a-zA-Z0-9])C?(\d{1,2})\s*:\s*(\d{1,2})\s*,?\s*[\[(]?\s*'
    r'(?:n|ω|omega)\s*-\s*(\d{1,2})(?:\s*[\])])?(?![0-9A-Za-z])', re.I)
NUMBER = r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?'
CHAIN = re.compile(r'(?<![a-zA-Z0-9])(?:C(\d{1,2})|(\d{2}))\s*:\s*(\d{1,2})(?!\d)',re.I)
POSITIONED = re.compile(
    r'(?<![a-zA-Z0-9])(?:FA\s+)?C?(\d{1,2})\s*:\s*(\d{1,2})'
    r'\s*\(\s*((?:Δ\s*)?\d{1,2}[EZ]?(?:\s*,\s*(?:Δ\s*)?\d{1,2}[EZ]?){0,11})\s*\)',re.I)
PH = re.compile(r'(?<!\w)pH\s*=?\s*(\d+(?:\.\d+)?)(?![\d.]\d)',re.I)
UNIT = r'(?:[munpμµk]?mol|[munpμµk]?g|[munpμµ]?M|[munpμµ]?L|[munpμµ]?l|mL|[hH]|min|rpm|°C|%)(?:\s*/\s*(?:[munpμµk]?[gLl]|[munpμµk]?mol|h|min|s)){0,2}'
QUANTITY = re.compile(rf'(?<![\w.+-])({NUMBER})\s*({UNIT})(?![a-zA-Z0-9/])')
REPORTED = re.compile(rf'(?<![\w.+-])({NUMBER})(?:\s*(?:±|\+/-)\s*{NUMBER})?\s*({UNIT})(?![a-zA-Z0-9/])')


def normalize(text):
    return ' '.join(unicodedata.normalize('NFKC', str(text)).translate(DASH).split())


def unit_key(text):
    return re.sub(r'\s+', '', normalize(text)).replace('µ', 'μ')


def chain_key(match):
    return int(match[1] or match[2]),int(match[3])


def position_key(m):
    """Preserve each explicitly reported position and geometry, including unknowns."""
    positions=tuple(sorted((int(pos),geometry.upper()) for pos,geometry in
                           re.findall(r'(\d+)([EZ]?)',m[3],re.I)))
    return int(m[1]),int(m[2]),positions


def position_forms(m):
    # Enumerate lexical candidates, then check the complete tuple against one span.
    length,bonds,positions=position_key(m)
    if (len(positions)!=bonds or len({n for n,_ in positions})!=bonds or
            not all(0<n<length for n,_ in positions)):
        return ()
    return tuple(prefix+f'{length}:{bonds}' for prefix in ('C',''))


@dataclass(frozen=True)
class Lipid:
    carbon: int
    bonds: int
    omega: int

    @classmethod
    def from_match(cls, match):
        return cls(*map(int, match.groups()))

    def forms(self):
        return tuple(f'{prefix}{self.carbon}:{self.bonds}{gap}{mark}-{self.omega}'
                     for prefix in ('C', '') for gap in (' ', '') for mark in ('n', 'ω', 'omega'))

    def matches(self, text):
        return any(self.from_match(m)==self for m in LIPID.finditer(normalize(text)))


@dataclass(frozen=True)
class Measure:
    value: Decimal
    unit: str

    def in_text(self, text):
        text = normalize(text)
        text = re.sub(r'\\(?:mathrm|text)\s*\{([^{}]*)\}', lambda m: re.sub(r'\s+', '', m[1]), text)
        text = text.replace(r'\pm', '±').replace('$', ' ')
        text = re.sub(r'(?<=\d)\s*\.\s*(?=\d)', '.', text)
        return any(self.value == Decimal(m[1]) and self.unit == unit_key(m[2])
                   for m in REPORTED.finditer(text))

    def matching_rows(self, fields):
        for index,row in enumerate(fields.get('measurements') or []):
            if not isinstance(row, dict) or self.unit != unit_key(row.get('unit') or ''):
                continue
            try:
                if Decimal(str(row.get('value'))) == self.value:
                    yield index,row
            except InvalidOperation:
                continue

    def in_record(self, fields):
        return next(self.matching_rows(fields),None) is not None


def definitions(text, short):
    """Only report an expansion explicitly paired to a short form in this paper."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{1,14}', short):
        return ()
    pattern = re.compile(r'\(\s*' + re.escape(short) + r'\s*\)')
    chars = re.sub(r'[^a-z0-9]', '', short.casefold())
    found = []
    for m in pattern.finditer(text):
        window = re.split(r'[\n;:!?]|(?<!\d)\.\s+', text[max(0,m.start()-150):m.start()])[-1].strip()
        window = ' '.join(window.split()[-min(2*len(chars),len(chars)+5):])
        if not window:
            continue
        j = len(window)
        for i in reversed(range(len(chars))):
            j -= 1
            while j >= 0 and (window[j].lower() != chars[i] or (i==0 and j and window[j-1].isalnum())):
                j -= 1
            if j < 0:
                break
        if j >= 0 and len(window[j:]) > len(short) and window[j:] not in found:
            found.append(window[j:])
        if len(found) == 3:
            break
    return tuple(found)
