"""Private configuration backups and atomic, narrowly scoped connection updates."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import uuid

from dotenv import dotenv_values


def read_private(path: Path) -> tuple[bytes, dict]:
    if path.stat().st_mode & 0o077:
        raise PermissionError('连接配置须仅对文件所有者可读写。')
    raw = path.read_bytes()
    values = dict(dotenv_values(path))
    for key in ['DATA_DIR', 'PUBLIC_BASE_URL', 'NEO4J_POINTER_PATH', 'NEO4J_QUERY_SCRIPT']:
        if not values.get(key):
            raise ValueError(f'缺少操作者配置：{key}')
    if str(values.get('NEO4J_ENABLED')).lower() not in {'true', '1', 'yes'}:
        raise ValueError('Neo4j 连接尚未启用；本命令不会代替操作者启用连接。')
    if not Path(values['DATA_DIR']).is_absolute():
        raise ValueError('DATA_DIR 必须为绝对路径。')
    return raw, values


def rewrite(raw: bytes, updates: dict[str, str]) -> bytes:
    lines, seen = [], set()
    for line in raw.decode('utf-8').splitlines():
        key = line.split('=', 1)[0].strip().removeprefix('export ').strip()
        if key in updates:
            if key in seen:
                raise ValueError(f'连接配置包含重复字段：{key}')
            lines.append(key + '=' + json.dumps(updates[key], ensure_ascii=False))
            seen.add(key)
        else:
            lines.append(line)
    for key in updates.keys() - seen:
        lines.append(key + '=' + json.dumps(updates[key], ensure_ascii=False))
    return ('\n'.join(lines) + '\n').encode()


def atomic_write(path: Path, content: bytes) -> None:
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.pending-', dir=path.parent)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def backup(folder: Path, content: bytes) -> Path:
    name = f'server-{time.time_ns()}-{uuid.uuid4().hex[:8]}.env'
    path = folder / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(content)
    return path


def unchanged(path: Path, expected: bytes) -> None:
    if hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(expected).digest():
        raise RuntimeError('配置已被其他操作修改；本次不覆盖，请重新检查。')


@contextmanager
def update_lock(data_dir: Path):
    folder = data_dir / 'server/neo4j-updates'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (folder / 'update.lock').open('a+b') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield folder
