"""Adapt existing extraction evidence without changing or inferring source claims."""
from .projection import known


MESSAGES = {
    'no_reported_quote': '这条记录未提取到原文引句，来源引用仍保留。',
    'singleton_evidence_object': '原始证据为单个对象，已兼容展示；原始数据未改动。',
    'invalid_evidence_container': '原始证据格式异常，保留原始字段供核对。',
    'invalid_evidence_entry': '部分原始证据条目格式异常，未计作引句。',
    'empty_evidence_quote': '部分证据条目的引句为空或格式异常，未计入引句数。',
    'missing_evidence_location': '部分引句未提取章节、段落或表图位置。',
}


def location_label(location):
    """Preserve every populated location key; labels do not assert verification."""
    if not isinstance(location, dict):
        return str(location) if known(location) else '未提取位置'
    labels = {'section': '章节', 'paragraph': '段落', 'table': '表格',
              'figure': '图片', 'supplementary': '补充材料'}
    return ' · '.join(labels.get(key, key) + '：' + str(value)
        for key, value in location.items() if known(value)) or '未提取位置'


def extracted_evidence(fields):
    """Return usable quote entries with stable original positions and issue codes.

    A single object is a compatibility view, never rewritten in the original.
    Each quote remains record/claim evidence, not an inferred leaf-field link.
    """
    raw = fields.get('evidence_spans')
    issues = set()
    if isinstance(raw, dict):
        issues.add('singleton_evidence_object')
        candidates = [(0, raw)]
    elif isinstance(raw, list):
        candidates = enumerate(raw)
    else:
        candidates = []
        if raw is not None:
            issues.add('invalid_evidence_container')
    entries = []
    for position, item in candidates:
        if not isinstance(item, dict):
            issues.add('invalid_evidence_entry')
            continue
        quote = item.get('quote')
        if not isinstance(quote, str) or not quote.strip():
            issues.add('empty_evidence_quote')
            continue
        location = item.get('source_location')
        if not known(location):
            issues.add('missing_evidence_location')
        entries.append({'position': position, 'quote': quote, 'claim': item.get('claim'),
            'source_location': location, 'location_label': location_label(location),
            'extraction_metadata': {key: value for key, value in item.items()
                if key not in {'quote', 'claim', 'source_location'}},
            'verified': False, 'support_scope': 'reported_claim_quote',
            'status': 'reported_quote_not_field_validation'})
    if not entries:
        issues.add('no_reported_quote')
    codes = sorted(issues)
    status = {'state': 'attention' if codes else 'available', 'quote_count': len(entries),
        'codes': codes, 'messages': [MESSAGES[code] for code in codes],
        'scope': 'reported_claim_quote_not_independent_field_validation'}
    return entries, status
