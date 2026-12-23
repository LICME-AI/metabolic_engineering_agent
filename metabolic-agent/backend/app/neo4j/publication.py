"""Discover only the formally published, signed entity/science release pair."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

from .client import Connection, GraphClient, Neo4jQueryError
from .records import read_record


def fingerprint(value: dict) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def read_document(path: Path) -> tuple[bytes, dict]:
    if not path.is_absolute() or not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        raise Neo4jQueryError('正式发布文件缺失或超过读取上限。')
    raw = path.read_bytes()
    if len(raw) > 8 * 1024 * 1024:
        raise Neo4jQueryError('正式发布文件超过读取上限。')
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise Neo4jQueryError('正式发布文件必须是 JSON 对象。')
    return raw, result


def read_object(path: Path) -> dict:
    return read_document(path)[1]


def signed_manifest(descriptor: dict, schema: str) -> dict:
    if not isinstance(descriptor, dict) or descriptor.get('trial_id'):
        raise Neo4jQueryError('不能采用试验或暂存发布。')
    manifest = read_object(Path(descriptor['manifest_path']))
    if (fingerprint(manifest) != descriptor.get('manifest_sha256')
            or manifest.get('release_id') != descriptor.get('release_id')
            or manifest.get('schema') != schema):
        raise Neo4jQueryError('正式发布签名、版本或 schema 不匹配。')
    return manifest


@dataclass(frozen=True)
class PublishedTarget:
    connection: Connection
    pointer: Path
    pointer_sha256: str
    counts: dict

    @property
    def versions(self) -> dict:
        return {'entity_release_id': self.connection.entity_release,
                'quality_release_id': self.connection.quality_release}

    @property
    def updates(self) -> dict[str, str]:
        return {'NEO4J_ENTITY_RELEASE': self.connection.entity_release,
                'NEO4J_QUALITY_RELEASE': self.connection.quality_release,
                'NEO4J_ENDPOINT': self.connection.endpoint,
                'NEO4J_QUERY_PYTHON': str(self.connection.query_python)}

    def assert_current(self) -> None:
        if hashlib.sha256(self.pointer.read_bytes()).hexdigest() != self.pointer_sha256:
            raise Neo4jQueryError('检查期间正式发布指针变化，请重新运行命令；没有采用中间版本。')


def discover(values: dict) -> PublishedTarget:
    pointer = Path(values['NEO4J_POINTER_PATH'])
    pointer_raw, current = read_document(pointer)
    if (current.get('state') != 'accepted_effective_knowledge_graph'
            or current.get('schema') != 'qualified_knowledge_graph_v4'):
        raise Neo4jQueryError('指针不是当前支持的正式已验收发布。')
    entity = signed_manifest(current['entity_extension'], 'entity_identity_extension_v1')
    quality = signed_manifest(current['quality_extension'], 'kg_quality_v2')
    if entity.get('base_quality_descriptor') != current['quality_extension']:
        raise Neo4jQueryError('实体发布与科学数据基线不兼容。')
    runtime = read_object(Path(current['entity_extension']['config_path']))
    if Path(runtime['current_pointer']).resolve() != pointer.resolve():
        raise Neo4jQueryError('运行配置指向另一份发布指针。')
    service = runtime['service']
    host, port = service['host'], service['port']
    if (not isinstance(host, str) or not host or any(c in host for c in '/?#@')
            or type(port) is not int or not 1 <= port <= 65535):
        raise Neo4jQueryError('正式查询服务地址不符合契约。')
    host = '127.0.0.1' if host == '0.0.0.0' else '::1' if host == '::' else host
    endpoint = f'http://[{host}]:{port}' if ':' in host else f'http://{host}:{port}'
    python = Path(runtime['python_env']) / 'bin/python'
    script = Path(values['NEO4J_QUERY_SCRIPT'])
    if not all(p.is_absolute() and p.is_file() for p in [python, script]):
        raise Neo4jQueryError('正式版只读查询环境或固定入口不可用。')
    timeout = float(values.get('NEO4J_TIMEOUT_SECONDS') or 25)
    maximum = int(values.get('NEO4J_MAX_RESPONSE_BYTES') or 524288)
    if not 0 < timeout <= 45 or not 4096 <= maximum <= 1048576:
        raise Neo4jQueryError('连接预算配置不合法。')
    connection = Connection(endpoint, entity['release_id'], quality['release_id'], timeout, maximum,
                            pointer, python, script)
    return PublishedTarget(connection, pointer, hashlib.sha256(pointer_raw).hexdigest(),
                           {'entity_mentions': entity.get('counts', {}).get('mentions'),
                            'identity_entities': entity.get('counts', {}).get('canonical_entities'),
                            'source_records': quality.get('records'), 'papers': quality.get('papers')})


def probe(target: PublishedTarget, query: str) -> dict:
    target.assert_current()
    result = GraphClient(target.connection).search(query, limit=1)
    mentions = result['matched_mentions']
    if not mentions or not mentions[0].get('record_id'):
        raise Neo4jQueryError('检查词没有返回来源记录；请用 --probe-query 选择本库确实存在的实体。')
    record_id = mentions[0]['record_id']
    record = read_record(target.connection, record_id)
    if record['state'] != 'found':
        raise Neo4jQueryError('新正式版的记录回读未通过，不能切换。')
    target.assert_current()
    return {'entity_query': 'passed', 'record_read': 'passed', 'record_id': record_id}
