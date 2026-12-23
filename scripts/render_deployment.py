"""Render HTTP proxy and user-service files; never install or activate them."""
from __future__ import annotations

import argparse
import ipaddress
import json
from pathlib import Path
import re
import sys
import traceback
from urllib.parse import urlsplit, urlunsplit

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = frozenset({'APP_ROOT', 'PYTHON_BIN', 'APP_CONFIG', 'NGINX_RUNTIME_DIR',
    'PUBLIC_SERVER_NAMES', 'LISTEN_ADDRESS', 'HTTP_PORT', 'UPSTREAM_URL',
    'CPU_QUOTA', 'MEMORY_MAX', 'TASKS_MAX'})
LABEL = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z')
MARKER = re.compile(r'\{\{([A-Z_][A-Z_0-9]*)\}\}')


def validate(values: dict) -> dict[str, str]:
    unknown = set(values) - REQUIRED
    if unknown:
        raise ValueError('Unsupported deployment keys: ' + ', '.join(sorted(unknown)))
    missing = [key for key in sorted(REQUIRED) if not values.get(key)]
    if missing:
        raise ValueError('Required explicit deployment keys: ' + ', '.join(missing))
    data = {key: str(value) for key, value in values.items()}
    for key, value in data.items():
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError('Control characters are not allowed in ' + key)
    for key in ('APP_ROOT', 'PYTHON_BIN', 'APP_CONFIG', 'NGINX_RUNTIME_DIR'):
        path = Path(data[key])
        if not path.is_absolute() or '..' in path.parts or not re.fullmatch(r'[A-Za-z0-9_./-]+', data[key]):
            raise ValueError('Invalid absolute deployment path: ' + key)
    names = data['PUBLIC_SERVER_NAMES'].split()
    if not names or any(len(name) > 253 or not all(LABEL.fullmatch(label)
            for label in name.rstrip('.').split('.')) for name in names):
        raise ValueError('Invalid PUBLIC_SERVER_NAMES')
    data['PUBLIC_SERVER_NAMES'] = ' '.join(names)
    try:
        address = ipaddress.ip_address(data['LISTEN_ADDRESS'])
        if getattr(address, 'scope_id', None) is not None:
            raise ValueError('scoped listen addresses are not supported')
        port = int(data['HTTP_PORT'])
        if not 1 <= port <= 65535:
            raise ValueError('port outside valid range')
    except ValueError as error:
        raise ValueError('Invalid LISTEN_ADDRESS or HTTP_PORT') from error
    data['SERVER_LISTEN'] = (f'[{address}]' if address.version == 6 else str(address)) + ':' + str(port)
    try:
        url = urlsplit(data['UPSTREAM_URL'])
        if (url.scheme != 'http' or url.username is not None or url.password is not None or url.query or url.fragment or
                url.path not in {'', '/'} or not url.hostname):
            raise ValueError('not a loopback HTTP root')
        upstream_address = ipaddress.ip_address(url.hostname)
        upstream_port = url.port
        if (not upstream_address.is_loopback or getattr(upstream_address, 'scope_id', None) is not None or
                upstream_port is None or not 1 <= upstream_port <= 65535):
            raise ValueError('not an unscoped loopback address and nonzero port')
    except ValueError as error:
        raise ValueError('Invalid UPSTREAM_URL; use an explicit loopback HTTP endpoint') from error
    upstream_host = f'[{upstream_address}]' if upstream_address.version == 6 else str(upstream_address)
    data['UPSTREAM_URL'] = urlunsplit(('http', upstream_host + ':' + str(upstream_port), url.path, '', ''))
    cpu = data['CPU_QUOTA']
    if cpu != 'none' and (not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?%', cpu) or float(cpu[:-1]) <= 0):
        raise ValueError('Invalid CPU_QUOTA; choose a positive percent or none')
    memory = data['MEMORY_MAX']
    if memory != 'infinity' and not re.fullmatch(r'[1-9][0-9]*[KMGTPE]?', memory):
        raise ValueError('Invalid MEMORY_MAX; choose positive bytes/size or infinity')
    tasks = data['TASKS_MAX']
    if tasks != 'infinity' and not re.fullmatch(r'[1-9][0-9]*', tasks):
        raise ValueError('Invalid TASKS_MAX; choose a positive integer or infinity')
    lines = [] if cpu == 'none' else ['CPUQuota=' + cpu]
    lines.extend(['MemoryMax=' + memory, 'TasksMax=' + tasks])
    data['RESOURCE_DIRECTIVES'] = '\n'.join(lines)
    data['PYTHON_BIN_DIR'] = str(Path(data['PYTHON_BIN']).parent)
    return data


def render(config: Path, output: Path) -> list[Path]:
    # No interpolation of ambient environment variables or unrelated app secrets.
    data = validate(dict(dotenv_values(config, interpolate=False)))
    templates = {'nginx-http.conf.template': 'metabolic-agent.nginx.conf',
                 'metabolic-agent.service.template': 'metabolic-agent.service'}
    generated = {}
    for template, name in templates.items():
        text = (ROOT / 'deploy' / template).read_text()
        generated[output / name] = MARKER.sub(lambda match: data[match.group(1)], text)
    existing = [path for path in generated if path.exists()]
    if existing:
        raise FileExistsError('Refusing to overwrite rendered configuration: ' + str(existing[0]))
    output.mkdir(parents=True, exist_ok=True)
    for path, text in generated.items():
        with path.open('x') as stream:
            stream.write(text)
        path.chmod(0o600)
    return list(generated)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    paths = render(args.config, args.output_dir)
    print(json.dumps({'rendered': [str(path) for path in paths], 'applied': False}))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
