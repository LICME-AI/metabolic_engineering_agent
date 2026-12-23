"""Validate a small evidence census against the sealed catalog it describes."""
import hashlib
import json
from pathlib import Path


def binding(manifest):
    return {key: manifest[key] for key in ['sha256', 'input_identity', 'versions']}


def load_summary(manifest, *, verify=True):
    path = manifest.get('evidence_summary')
    if not path:
        return None
    path = Path(path)
    if not path.is_absolute() or path.is_symlink() or path.stat().st_size > 16 * 1024**2:
        raise ValueError('Evidence summary is missing, redirected, or over budget')
    raw = path.read_bytes()
    if verify and hashlib.sha256(raw).hexdigest() != manifest.get('evidence_summary_sha256'):
        raise ValueError('Evidence summary checksum differs')
    result = json.loads(raw)
    if result.get('schema') != 'metabolic_library_evidence_v1' or result.get('binding') != binding(manifest):
        raise ValueError('Evidence summary belongs to another accepted version')
    for group, expected in [('all', manifest['counts']['records']), ('featured', manifest['counts']['featured_records'])]:
        counts = result['counts'][group]
        if counts['records'] != expected or not 0 <= counts['records_with_quotes'] <= expected:
            raise ValueError('Evidence summary record inventory differs')
        if not isinstance(counts['quotes'], int) or counts['quotes'] < counts['records_with_quotes']:
            raise ValueError('Evidence summary quote count is invalid')
    return result
