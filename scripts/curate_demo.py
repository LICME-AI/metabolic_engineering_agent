"""Build/install a source-bound display library from a fixed published KG release."""
import argparse
import json
from pathlib import Path
import sys
import traceback

from server_setup import load_config


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=root / 'configs/server.env')
    parser.add_argument('--targets', type=Path, required=True)
    parser.add_argument('--metadata', type=Path, required=True)
    parser.add_argument('--mentions', type=Path, required=True)
    parser.add_argument('--spec', type=Path, default=root / 'configs/demo-selection.json')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--install', action='store_true')
    args = parser.parse_args()
    load_config(args.config)
    sys.path.insert(0, str(root / 'metabolic-agent/backend'))
    from app.demo.build import build, verify_application_split
    from app.demo.profile import profile, digest
    import hashlib
    targets = json.loads(args.targets.read_text())
    if args.profile.exists():
        data = json.loads(args.profile.read_text())
    else:
        data = profile(Path(targets['quality_root']))
        args.profile.parent.mkdir(parents=True, exist_ok=True)
        args.profile.write_text(json.dumps(data, ensure_ascii=False))
    versions = {k: targets[k] for k in ['entity_release', 'quality_release']}
    # Installation only consumes an already frozen, independently read-back dataset.
    if not args.install:
        manifest = build(data, json.loads(args.spec.read_text()), versions, args.output.resolve(),
                         json.loads(args.metadata.read_text()))
        verify_application_split(Path(targets['quality_root']), manifest)
        print(json.dumps({k: manifest[k] for k in ['id', 'record_count', 'numeric_measurements']}))
        return
    manifest = json.loads((args.output / 'manifest.json').read_text())
    verify_application_split(Path(targets['quality_root']), manifest)
    graph = json.loads((args.output / 'graph-readback.json').read_text())
    if (graph['dataset_id'] != manifest['id'] or graph['versions'] != versions
            or graph['records_checked'] != manifest['record_count'] or graph['neo4j_updates'] != 0
            or graph['manifest_sha256'] != digest(manifest)
            or graph['records_sha256'] != hashlib.sha256((args.output / 'records.jsonl').read_bytes()).hexdigest()):
        raise ValueError('Dataset lacks complete published graph readback')
    from app.demo.install import install
    receipt = install(args.output.resolve(), args.mentions, Path(targets['entity_manifest']).parent / 'decisions.sqlite')
    print(json.dumps(receipt, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
