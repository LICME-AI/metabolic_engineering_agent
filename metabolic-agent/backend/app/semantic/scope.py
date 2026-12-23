"""Frozen model/corpus configuration and the moving graph publication boundary."""
import json
from pathlib import Path

from .contracts import SemanticError, file_hash, profile_fingerprint


class Scope:
    def __init__(self, path, require_compatibility=True):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text())
        if self.data.get('schema') != 'metabolic_semantic_profile_v1':
            raise SemanticError('语义检索配置格式不受支持。')
        self.model = self.data['model']
        self.receipt = None
        if self.model['model_id'] != 'Qwen/Qwen3-Embedding-4B' or self.model['dimension'] != 1024:
            raise SemanticError('配置未使用现有证据的 Qwen 1024 维协议。')
        if not self.model['normalize_embeddings'] or self.model['document_prefix'] != '':
            raise SemanticError('文档编码前处理与原库协议不符。')
        self.pins = self.data['pins']
        self.corpus = self.data['corpus']
        limits = self.data['limits']
        if not (1 <= limits['candidate_count'] <= 256 and 1 <= limits['max_query_chars'] <= 500 and
                0 < limits['transaction_seconds'] <= 15 and 0 < limits['max_source_bytes'] <= 32 * 1024 * 1024):
            raise SemanticError('语义检索配置超出允许的读取预算。')
        for field in ['pointer', 'quality_config', 'quality_baseline']:
            self._absolute(self.pins[field])
        for field in ['manifest', 'lookup']:
            self._absolute(self.corpus[field])
        for path, expected in [(self.pins['quality_config'], self.pins['quality_config_sha256']),
                               (self.corpus['manifest'], self.corpus['manifest_sha256'])]:
            if file_hash(path) != expected:
                raise SemanticError('语料或图谱冻结配置指纹不匹配。')
        quality = json.loads(Path(self.pins['quality_config']).read_text())
        if quality.get('input_release') != self.corpus['version']:
            raise SemanticError('语料版本与科学图谱使用的基础发布不相容。')
        self.neo4j = quality['neo4j']
        self.stamps = {path: self.stamp(path) for path in [str(self.path), self.pins['quality_config'],
                                                        self.pins['quality_baseline'], self.corpus['manifest']]}
        self.fingerprint = profile_fingerprint(self.data)
        if require_compatibility:
            self.verify_receipt()
        self.assert_current()

    @staticmethod
    def _absolute(value):
        if not Path(value).is_absolute() or not Path(value).exists():
            raise SemanticError('语义检索资源缺失或不是绝对路径。')

    @staticmethod
    def stamp(path):
        value = Path(path).stat()
        return value.st_size, value.st_mtime_ns

    def verify_receipt(self):
        path = Path(self.data['compatibility_receipt'])
        if not path.is_file():
            raise SemanticError('尚未完成本地编码器与已存向量的数值相容性验证。')
        receipt = json.loads(path.read_text())
        if receipt.get('status') != 'passed' or receipt.get('profile_fingerprint') != self.fingerprint:
            raise SemanticError('编码器相容性回执缺失、失败或已失效。')
        if receipt.get('encoder_code_sha256') != file_hash(Path(__file__).with_name('encoder.py')):
            raise SemanticError('编码器实现与已验证版本不同，须重新检查相容性。')
        self.receipt = receipt

    def assert_current(self):
        raw = Path(self.pins['pointer']).read_bytes()
        pointer = json.loads(raw)
        if (pointer.get('entity_extension', {}).get('release_id') != self.pins['entity_release'] or
                pointer.get('quality_extension', {}).get('release_id') != self.pins['quality_release'] or
                file_hash(self.pins['pointer']) != self.pins['pointer_sha256']):
            raise SemanticError('正式图谱指针已变化；语义检索停止，须重新核验配置。')
        for path, stamp in self.stamps.items():
            if self.stamp(path) != stamp:
                raise SemanticError('冻结语义配置或语料清单发生变更。')
        return self.pins['pointer_sha256']

    def versions(self):
        return {key: self.pins[key] for key in ['entity_release', 'quality_release']} | {
            'corpus_version': self.corpus['version'], 'index_name': self.corpus['index_name'],
            'model_id': self.model['model_id'], 'model_revision': self.model['revision'],
            'dimension': self.model['dimension'], 'profile_fingerprint': self.fingerprint}
