"""Build a tiny immutable evidence census while reusing the existing indexes."""
from collections import Counter, OrderedDict
import argparse
import hashlib
import json
from pathlib import Path
import resource
import shutil
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.library.evidence import extracted_evidence
from app.library.evidence_summary import binding, load_summary
from app.library.projection import digest
from app.library.store import Library


def build(catalog, output, *, seconds=900):
    started = time.monotonic()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (output / 'manifest.json').exists() or (output / 'evidence-summary.json').exists():
        raise ValueError('An evidence census cannot overwrite an existing release')
    if shutil.disk_usage(output).free < 64 * 1024**2:
        raise RuntimeError('Evidence census requires at least 64 MiB free')
    library = Library(catalog)
    before = library.stamp()
    db = sqlite3.connect(library.database.as_uri() + '?mode=ro', uri=True)
    db.execute('PRAGMA query_only=ON')
    db.execute('PRAGMA cache_size=-8192')
    db.set_progress_handler(lambda: int(time.monotonic() - started > seconds), 10000)
    counts = {group: Counter(records=0, quotes=0, records_with_quotes=0, records_with_issues=0)
        for group in ['all', 'featured']}
    issues = {}
    handles = OrderedDict()
    bytes_read = 0
    last_report = started
    try:
        for rid, shard, off, size, expected, featured in db.execute(
                'SELECT rid,shard,off,size,original_sha,featured FROM records NOT INDEXED'):
            if time.monotonic() - started > seconds:
                raise TimeoutError('Evidence census exceeded its time budget')
            if Path(shard).is_absolute() or '..' in Path(shard).parts or size > 8 * 1024**2:
                raise ValueError('Original extraction reference is invalid')
            if shard not in handles:
                if len(handles) == 8:
                    handles.popitem(last=False)[1].close()
                handles[shard] = (Path(library.manifest['input_project']) / shard).open('rb')
            handles.move_to_end(shard)
            stream = handles[shard]
            stream.seek(off)
            raw = stream.read(size)
            bytes_read += len(raw)
            row = json.loads(raw)
            original = row['original']
            if original['id'] != rid or digest(original) != expected or row['original_sha256'] != expected:
                raise ValueError('Original extraction checksum differs')
            entries, status = extracted_evidence(original.get('fields') or {})
            for group in ['all'] + (['featured'] if featured else []):
                counts[group].update(records=1, quotes=len(entries), records_with_quotes=int(bool(entries)),
                    records_with_issues=int(bool(status['codes'])))
            if status['codes']:
                issues[rid] = status
            if time.monotonic() - last_report > 30:
                print(json.dumps({'records': counts['all']['records'], 'seconds': round(time.monotonic() - started, 1)}), flush=True)
                last_report = time.monotonic()
    finally:
        for stream in handles.values():
            stream.close()
        db.close()
    library.assert_current()
    if before != library.stamp():
        raise ValueError('Original catalog changed during the census')
    manifest = dict(library.manifest)
    summary = {'schema': 'metabolic_library_evidence_v1', 'binding': binding(manifest),
        'counts': {group: dict(value) for group, value in counts.items()}, 'records_with_issues': issues,
        'definition': 'Nonempty reported quote entries; duplicates retained; not independent leaf-field support.',
        'input_catalog_manifest_sha256': hashlib.sha256(Path(catalog).read_bytes()).hexdigest()}
    encoded = (json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()
    if len(encoded) > 16 * 1024**2:
        raise RuntimeError('Evidence census exceeds the 16 MiB artifact budget')
    summary_path = output / 'evidence-summary.json'
    with summary_path.open('xb') as stream:
        stream.write(encoded)
    summary_path.chmod(0o400)
    manifest.update(evidence_summary=str(summary_path), evidence_summary_sha256=hashlib.sha256(encoded).hexdigest())
    load_summary(manifest)
    manifest_path = output / 'manifest.json'
    with manifest_path.open('x') as stream:
        json.dump(manifest, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write('\n')
    manifest_path.chmod(0o400)
    return {'counts': summary['counts'], 'summary_bytes': len(encoded), 'source_bytes_read': bytes_read,
        'seconds': round(time.monotonic() - started, 3), 'indexes_reused': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=900)
    args = parser.parse_args()
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
    try:
        print(json.dumps(build(args.catalog, args.output, seconds=args.seconds)), flush=True)
    except Exception:
        import traceback
        traceback.print_exc()
        raise SystemExit(1)
