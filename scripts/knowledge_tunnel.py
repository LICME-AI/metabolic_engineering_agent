"""Launch a pinned-host SSH reverse tunnel; let the service manager restart it."""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import re
import shlex
import traceback


def command(config):
    value = json.loads(config.read_text(encoding='utf-8'))
    if config.stat().st_mode & 0o077:
        raise PermissionError('Tunnel configuration must have mode 0600')
    if set(value) != {'host', 'user', 'ssh_port', 'remote_port', 'local_port', 'identity', 'known_hosts'}:
        raise ValueError('Unexpected tunnel configuration fields')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', value['host']):
        raise ValueError('Invalid tunnel target')
    if not re.fullmatch(r'[a-z_][a-z0-9_-]{0,31}', value['user']):
        raise ValueError('Invalid tunnel user')
    for name in ('ssh_port', 'local_port', 'remote_port'):
        minimum = 1 if name == 'ssh_port' else 1024
        if type(value[name]) is not int or not minimum <= value[name] <= 65535:
            raise ValueError('Invalid tunnel port')
    for name in ('identity', 'known_hosts'):
        path = Path(value[name])
        if not path.is_absolute() or not path.is_file() or path.is_symlink() or path.stat().st_mode & 0o077:
            raise PermissionError('Tunnel identity and known_hosts must be absolute private regular files')
    return ['/usr/bin/ssh', '-NT', '-F', '/dev/null', '-i', value['identity'], '-p', str(value['ssh_port']),
        '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none',
        '-o', 'StrictHostKeyChecking=yes', '-o', 'HostKeyAlgorithms=ssh-ed25519',
        '-o', 'UserKnownHostsFile=' + value['known_hosts'], '-o', 'GlobalKnownHostsFile=/dev/null',
        '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
        '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=10',
        '-R', f"127.0.0.1:{value['remote_port']}:127.0.0.1:{value['local_port']}",
        value['user'] + '@' + value['host']]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--check', action='store_true', help='Show the command without connecting')
    args = parser.parse_args()
    argv = command(args.config)
    if args.check:
        print(shlex.join(argv))
    else:
        os.execv(argv[0], argv)


if __name__ == '__main__':
    try:
        main()
    except Exception:
        logging.getLogger(__name__).error('Knowledge tunnel failed:\n%s', traceback.format_exc())
        raise SystemExit(1)
