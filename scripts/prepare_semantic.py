"""Freeze the existing corpus/model protocol for read-only semantic retrieval."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import traceback
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.semantic.contracts import file_hash


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/server.env')
    parser.add_argument('--corpus-pointer', type=Path, required=True)
    parser.add_argument('--encoder-python', type=Path, required=True)
    parser.add_argument('--gpu', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError('Choose a new versioned semantic profile path')
    values = dotenv_values(args.config)
    pointer = Path(values['NEO4J_POINTER_PATH'])
    publication = json.loads(pointer.read_text())
    quality_config = Path(publication['quality_extension']['config_path'])
    quality = json.loads(quality_config.read_text())
    corpus_pointer = json.loads(args.corpus_pointer.read_text())
    if not corpus_pointer.get('production_ready') or corpus_pointer['version'] != quality['input_release']:
        raise ValueError('Published graph and accepted production corpus do not refer to the same base release')
    ready_path = Path(corpus_pointer['config_path'])
    ready = yaml.safe_load(ready_path.read_text())
    manifest = Path(ready['manifest_path'])
    data = json.loads(manifest.read_text())
    embedding = ready['embedding']
    root = Path(embedding['local_path'])
    weights = json.loads((root / 'model.safetensors.index.json').read_text())
    names = ['config.json', 'tokenizer.json', 'tokenizer_config.json', 'modules.json',
             'model.safetensors.index.json', 'config_sentence_transformers.json',
             'sentence_bert_config.json', '1_Pooling/config.json', *sorted(set(weights['weight_map'].values()))]
    fingerprints = {}
    for name in names:
        path = root / name
        if not path.is_file():
            if name.endswith('.safetensors') or name in {'config.json', 'tokenizer.json'}:
                raise FileNotFoundError('Required local model file is absent: ' + name)
            continue
        stat = path.stat()
        fingerprints[name] = {'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns}
        if path.suffix == '.json':
            fingerprints[name]['sha256'] = file_hash(path)
    gpu_rows = subprocess.check_output(['nvidia-smi', '--query-gpu=index,uuid,memory.free,utilization.gpu',
                                       '--format=csv,noheader,nounits'], text=True)
    selected = next([x.strip() for x in line.split(',')] for line in gpu_rows.splitlines()
                    if int(line.split(',')[0]) == args.gpu)
    if int(selected[2]) < 20 * 1024 or int(selected[3]) > 10:
        raise RuntimeError('Selected GPU is not sufficiently free; no other device was selected automatically')
    baseline = quality_config.parent / 'baseline.sqlite'
    with sqlite3.connect(baseline.resolve().as_uri() + '?mode=ro', uri=True) as db:
        published = {r[0] for r in db.execute('SELECT id FROM papers')}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    cache = args.output.parent / 'runtime-cache'
    cache.mkdir(exist_ok=True)
    locks = args.output.parent.parent / 'device-locks'
    locks.mkdir(exist_ok=True)
    result = {
        'schema': 'metabolic_semantic_profile_v1',
        'created_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
        'pins': {'pointer': str(pointer), 'pointer_sha256': file_hash(pointer),
                 'entity_release': values['NEO4J_ENTITY_RELEASE'], 'quality_release': values['NEO4J_QUALITY_RELEASE'],
                 'quality_config': str(quality_config), 'quality_config_sha256': file_hash(quality_config),
                 'quality_baseline': str(baseline)},
        'corpus': {'version': corpus_pointer['version'], 'manifest': str(manifest),
                   'manifest_sha256': file_hash(manifest), 'lookup': ready['lookup_path'],
                   'index_name': ready['vector_index']['index_name'], 'label': ready['vector_index']['label'],
                   'manifest_papers': len(data['papers']),
                   'published_overlap_papers': sum(p['paper_id'] in published for p in data['papers'])},
        'model': {key: embedding[key] for key in ['model_id', 'revision', 'dimension', 'local_path',
                                                 'max_tokens', 'query_prefix']},
        'runtime': {'encoder_python': str(args.encoder_python.resolve()),
                    'graph_python': values['NEO4J_QUERY_PYTHON'], 'cache_dir': str(cache.resolve()),
                    'device_lock': str((locks / (selected[1] + '.lock')).resolve())},
        'limits': {'max_query_chars': 500, 'candidate_count': 128, 'max_source_bytes': 32 * 1024 * 1024,
                   'transaction_seconds': 12},
        'compatibility_receipt': str(args.output.with_name(args.output.stem + '-compatibility.json').resolve())}
    result['model'].update(document_prefix='', normalize_embeddings=True, device='cuda:0',
        gpu_uuid=selected[1], cpu_threads=4, min_free_gpu_bytes=16 * 1024 ** 3,
        gpu_memory_fraction=0.20, file_fingerprints=fingerprints)
    from app.neo4j.operator_config import atomic_write
    atomic_write(args.output, (json.dumps(result, ensure_ascii=False, indent=2) + '\n').encode())
    from app.semantic.scope import Scope
    scope = Scope(args.output, require_compatibility=False)
    print(json.dumps({'profile': str(args.output), 'fingerprint': scope.fingerprint,
                      'versions': scope.versions(), 'published_overlap_papers': result['corpus']['published_overlap_papers']}, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
