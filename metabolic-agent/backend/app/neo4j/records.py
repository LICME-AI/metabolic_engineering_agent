"""Invoke the existing read-only KG CLI with fixed arguments and bounded pipes."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import selectors
import signal
import subprocess
import time
import traceback

from .client import Connection, Neo4jQueryError

log = logging.getLogger(__name__)


def _pointer_signature(config: Connection) -> str:
    if config.pointer is None or not config.pointer.is_absolute():
        raise Neo4jQueryError("Neo4j 记录读取入口尚未配置。")
    raw = config.pointer.read_bytes()
    value = json.loads(raw)
    if (value.get('entity_extension', {}).get('release_id') != config.entity_release
            or value.get('quality_extension', {}).get('release_id') != config.quality_release):
        raise Neo4jQueryError("正式图谱指针已变更，记录读取已停止；请显式选择版本。")
    return hashlib.sha256(raw).hexdigest()


def _run(command: list[str], timeout: float, max_bytes: int) -> bytes:
    allowed_env = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TZ', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'LD_LIBRARY_PATH')
    environment = {k: os.environ[k] for k in allowed_env if k in os.environ}
    environment['PYTHONDONTWRITEBYTECODE'] = '1'
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True,
                               env=environment)
    output = bytearray()
    total = 0
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            for label, stream in [('out', process.stdout), ('err', process.stderr)]:
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, label)
            while selector.get_map():
                if time.monotonic() >= deadline:
                    raise Neo4jQueryError("Neo4j 记录读取超时。")
                for key, _ in selector.select(min(0.2, max(0, deadline - time.monotonic()))):
                    block = os.read(key.fd, 16384)
                    if not block:
                        selector.unregister(key.fileobj)
                        continue
                    total += len(block)
                    if total > max_bytes:
                        raise Neo4jQueryError("Neo4j 记录内容超出读取上限。")
                    if key.data == 'out':
                        output.extend(block)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Neo4jQueryError("Neo4j 记录读取超时。")
            if process.wait(timeout=remaining) != 0:
                raise Neo4jQueryError("Neo4j 只读查询进程未正常完成。")
        return bytes(output)
    finally:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                log.error("KG query process already exited:\n%s", traceback.format_exc())
            process.wait()
        process.stdout.close()
        process.stderr.close()


def read_record(config: Connection, record_id: str) -> dict:
    if (not isinstance(record_id, str) or not 1 <= len(record_id) <= 200
            or any(ord(c) < 32 for c in record_id)):
        raise Neo4jQueryError("record_id 必须是查询真实返回的记录编号，最长 200 字。")
    try:
        signature = _pointer_signature(config)
        for path in [config.query_python, config.query_script]:
            if path is None or not path.is_absolute() or not path.is_file():
                raise Neo4jQueryError("Neo4j 只读查询解释器或入口配置不完整。")
        command = [str(config.query_python), '-B', str(config.query_script), '--pointer',
                   str(config.pointer), '--record-id=' + record_id, '--limit', '1']
        content = _run(command, config.timeout, config.max_bytes)
        if _pointer_signature(config) != signature:
            raise Neo4jQueryError("查询期间图谱指针发生变更，已拒绝结果。")
        rows = [json.loads(line) for line in content.splitlines() if line.strip()]
        if len(rows) > 1:
            raise Neo4jQueryError("Neo4j 返回了超出请求范围的记录。")
        if not rows:
            return {'state': 'not_found', 'record_id': record_id,
                    'entity_release_id': config.entity_release, 'quality_release_id': config.quality_release}
        row = rows[0]
        normalization = row.get('normalization', {})
        if (row.get('record_id') != record_id
                or normalization.get('entity_release_id') != config.entity_release
                or normalization.get('quality_release_id') != config.quality_release):
            raise Neo4jQueryError("Neo4j 记录或版本不符合请求，已拒绝结果。")
        return {'state': 'found', 'entity_release_id': config.entity_release,
                'quality_release_id': config.quality_release, 'record': row}
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError, Neo4jQueryError) as exc:
        log.error("Published graph record read failed:\n%s", traceback.format_exc())
        raise Neo4jQueryError("Neo4j 记录读取失败；没有使用其他版本或本地样例替代。") from exc
