"""Version the packaged module graph and add HTTP compatibility without npm dependencies."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import traceback


def build(root: Path, manifest_path: Path) -> dict:
    dist = root / 'metabolic-agent/frontend/dist'
    assets = dist / 'assets'
    helper = (root / 'metabolic-agent/frontend/compat/browser-compat.js').read_bytes()
    originals = {p.name: p.read_bytes() for p in assets.glob('*.js')
                 if '-httpcompat-' not in p.name and not p.name.startswith('browser-compat-')}
    patched = {name: raw.decode('utf-8') for name, raw in originals.items()}
    replacements = {
        'onClick:()=>navigator.clipboard.writeText(a.content).then(()=>Pn("已复制"))':
        'onClick:()=>globalThis.MetabolicBrowserCompat.copyText(a.content).then(copied=>copied&&Pn("已复制"))',
        'onClick:()=>{navigator.clipboard.writeText(v.text),K("已复制"),R(null)}':
        'onClick:()=>{globalThis.MetabolicBrowserCompat.copyText(v.text).then(copied=>copied&&K("已复制")),R(null)}',
    }
    for before, after in replacements.items():
        count = sum(text.count(before) for text in patched.values())
        if count != 1:
            raise ValueError(f'Expected exactly one known clipboard handler; found {count}')
        patched = {name: text.replace(before, after) for name, text in patched.items()}
    digest = hashlib.sha256(helper)
    for name in sorted(patched):
        digest.update(name.encode() + b'\0' + patched[name].encode() + b'\0')
    version = digest.hexdigest()[:12]
    mapping = {name: name[:-3] + '-httpcompat-' + version + '.js' for name in patched}
    helper_name = 'browser-compat-' + hashlib.sha256(helper).hexdigest()[:12] + '.js'

    def remap(text):
        for old, new in mapping.items():
            text = text.replace(old, new)
        return text

    index_path = dist / 'index.html'
    original_index = index_path.read_bytes()
    html = remap(original_index.decode('utf-8'))
    if 'browser-compat-' in html:
        raise ValueError('The homepage already includes a compatibility release')
    marker = '    <script type="module"'
    if html.count(marker) != 1:
        raise ValueError('Expected one frontend entry module')
    html = html.replace(marker, f'    <script src="/assets/{helper_name}"></script>\n' + marker)
    new_files = {assets / helper_name: helper}
    new_files.update({assets / mapping[name]: remap(text).encode() for name, text in patched.items()})
    for path in new_files:
        if path.exists():
            raise FileExistsError(f'Refusing to overwrite an existing asset: {path.name}')
    if manifest_path.exists():
        raise FileExistsError(f'Manifest already exists: {manifest_path}')
    for path, raw in new_files.items():
        path.write_bytes(raw)
    index_path.write_text(html, encoding='utf-8')
    manifest = {
        'release': 'httpcompat-' + version,
        'original_index_sha256': hashlib.sha256(original_index).hexdigest(),
        'original_assets': {name: hashlib.sha256(raw).hexdigest() for name, raw in originals.items()},
        'helper_asset': 'metabolic-agent/frontend/dist/assets/' + helper_name,
        'files': {path.relative_to(root).as_posix(): hashlib.sha256(raw).hexdigest()
                  for path, raw in new_files.items()},
        'module_mapping': mapping,
    }
    manifest['files'][index_path.relative_to(root).as_posix()] = hashlib.sha256(html.encode()).hexdigest()
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--manifest', type=Path, required=True)
    args = parser.parse_args()
    manifest = build(args.root, args.manifest)
    print(json.dumps({'release': manifest['release'], 'files': len(manifest['files'])}))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc())
        raise SystemExit(1)
