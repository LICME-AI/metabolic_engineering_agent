"""Bounded literal/format matching with offsets into the unmodified source text."""
from array import array
import re


SYMBOLS = {'pm': '±', 'times': '×', 'alpha': 'α', 'beta': 'β',
    'gamma': 'γ', 'delta': 'δ', 'mu': 'μ', 'Delta': 'Δ'}
FORMATTING = {'mathrm', 'textrm', 'text', 'mathit', 'mathbf', 'operatorname', 'left', 'right'}
TOKEN = re.compile(r'\\([A-Za-z]+)|\\([^A-Za-z])|\s+|[${}]|.', re.S)


def formatted(text):
    """Only remove known typography; unknown commands remain literal content."""
    characters, starts, ends = [], array('I'), array('I')
    for match in TOKEN.finditer(text):
        token, command, escaped = match.group(), match.group(1), match.group(2)
        if token.isspace() or token in {'$', '{', '}'} or command in FORMATTING:
            continue
        value = SYMBOLS.get(command, token) if command else (escaped or token)
        characters.append(value)
        starts.extend([match.start()] * len(value))
        ends.extend([match.end()] * len(value))
    return ''.join(characters), starts, ends


def locate_quote(text, quote):
    if not isinstance(quote, str) or not quote.strip() or len(quote) > 6000:
        return None
    start = text.find(quote)
    if start >= 0:
        return {'start': start, 'end': start + len(quote), 'method': 'exact_quote'}
    # Bound the extra character maps even when a published source is very large.
    if len(text) > 2_000_000:
        return None
    normalized, starts, ends = formatted(text)
    parts = re.split(r'\.{3}|…+', quote)
    needle = formatted(quote)[0]
    if len(needle) >= 24:
        offset = normalized.find(needle)
        if offset >= 0:
            first, last = starts[offset], ends[offset + len(needle) - 1]
            if last - first <= 6000:
                return {'start': first, 'end': last, 'method': 'format_normalized_quote'}
    if len(parts) > 1:
        pieces = [formatted(part)[0] for part in parts if part.strip()]
        if not pieces or any(len(piece) < 20 for piece in pieces):
            return None
        offsets, cursor = [], 0
        for piece in pieces:
            offset = normalized.find(piece, cursor)
            if offset < 0:
                return None
            offsets.append(offset)
            cursor = offset + len(piece)
        first, last = starts[offsets[0]], ends[cursor - 1]
        if last - first <= 6000:
            return {'start': first, 'end': last, 'method': 'quoted_segments_with_omission'}
    return None


def location_candidate(text, location):
    """A reported heading/figure label is a navigation candidate, not a match."""
    if not isinstance(location, dict):
        return None
    section = location.get('section')
    if isinstance(section, str) and 12 <= len(section) <= 240:
        match = re.search(re.escape(section), text, re.I)
        if match:
            return {'start': match.start(), 'method': 'reported_section_candidate'}
    for key, pattern in [('figure', r'(?:fig(?:ure)?\.?)[\s\xa0]*(\d+)'),
                         ('table', r'table[\s\xa0]*(\d+)')]:
        value = location.get(key)
        if not isinstance(value, str):
            continue
        number = re.search(pattern, value, re.I)
        if number:
            label = r'fig(?:ure)?\.?' if key == 'figure' else 'table'
            match = re.search(r'\b' + label + r'[\s\xa0]*' + re.escape(number[1]) + r'(?!\d)', text, re.I)
            if match:
                return {'start': match.start(), 'method': 'reported_' + key + '_candidate'}
    return None
