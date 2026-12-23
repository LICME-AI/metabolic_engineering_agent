"""Reproduce stored document vectors, then exercise natural-language query retrieval."""
import argparse
import json
import math
from pathlib import Path
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.semantic.process import JsonWorker
from app.semantic.scope import Scope
from app.semantic.contracts import file_hash


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--sample-id', action='append', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    scope = Scope(args.profile, require_compatibility=False)
    graph, encoder = JsonWorker(scope, 'graph', 90, True), JsonWorker(scope, 'encoder', 90, True)
    result = {'profile_fingerprint': scope.fingerprint, 'versions': scope.versions(),
              'protocol': scope.model | {'file_fingerprints': 'retained_in_profile'}, 'document_checks': []}
    try:
        for identity in args.sample_id:
            stored = graph.call('validate_read', chunk_id=identity)
            if stored['state'] != 'found':
                raise ValueError('Requested compatibility document is absent')
            vector = encoder.call('document', text=stored['passage']['text'])['vector']
            reference = stored['embedding']
            norm_a = math.sqrt(sum(x * x for x in vector))
            norm_b = math.sqrt(sum(x * x for x in reference))
            cosine = sum(a * b for a, b in zip(vector, reference)) / norm_a / norm_b
            maximum = max(abs(a - b) for a, b in zip(vector, reference))
            check = {'chunk_id': identity, 'cosine': cosine, 'max_abs_difference': maximum,
                     'source_sha256': stored['passage']['source_sha256'],
                     'passed': cosine >= 0.999 and maximum <= 0.005}
            result['document_checks'].append(check)
            print(json.dumps(check), flush=True)
            if not check['passed']:
                raise ValueError('Local document encoding is not sufficiently compatible with the stored vectors')
        result['query_checks'] = []
        for query in ['酿酒酵母生产对香豆酸，前体供应和改造策略',
                      'production of p-coumaric acid in Saccharomyces cerevisiae',
                      '提高微生物产品产量的碳流重定向策略']:
            start = time.monotonic()
            vector = encoder.call('query', text=query)['vector']
            found = graph.call('search', vector=vector, limit=3)
            if not found['hits']:
                raise ValueError('No verified source evidence returned for validation query')
            check = {'query': query, 'seconds': round(time.monotonic() - start, 3),
                     'hits': found['hits'], 'excluded': found['excluded']}
            result['query_checks'].append(check)
            print(json.dumps({'query': query, 'hits': len(found['hits']), 'seconds': check['seconds']}), flush=True)
        result['status'] = 'passed'
        result['encoder_code_sha256'] = file_hash(ROOT / 'metabolic-agent/backend/app/semantic/encoder.py')
        result['libraries'] = encoder.ready_info['libraries']
        from app.neo4j.operator_config import atomic_write
        encoded = (json.dumps(result, ensure_ascii=False, indent=2) + '\n').encode()
        atomic_write(Path(scope.data['compatibility_receipt']), encoded)
        args.output.write_bytes(encoded)
        print('Stored numerical compatibility and source-retrieval receipt', flush=True)
    finally:
        encoder.close()
        graph.close()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
