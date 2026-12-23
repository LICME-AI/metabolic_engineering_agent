"""Freeze the corpus and graph publication used by non-vector evidence tools."""
import hashlib
import json
from pathlib import Path


class CorpusError(RuntimeError):
    """A source cannot be returned within the published evidence boundary."""


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


class CorpusScope:
    def __init__(self, path, pointer_snapshot=None):
        self.path = Path(path)
        raw = self.path.read_bytes()
        self.data = json.loads(raw)
        if self.data.get('schema') != 'metabolic_corpus_profile_v1':
            raise CorpusError('不支持的正式原文配置。')
        self.pins, self.corpus = self.data['pins'], self.data['corpus']
        self.pointer_snapshot = Path(pointer_snapshot) if pointer_snapshot is not None else None
        self.pointer_path = self.pointer_snapshot or Path(self.pins['pointer'])
        if self.pointer_snapshot is not None and (not self.pointer_snapshot.is_absolute() or
                self.pointer_snapshot.stat().st_mode & 0o077):
            raise CorpusError('固定原文指针必须是仅所有者可访问的受控文件。')
        for key in ('pointer', 'quality_config', 'quality_baseline'):
            self.absolute(self.pointer_path if key == 'pointer' else self.pins[key])
        self.absolute(self.corpus['manifest'])
        limits = self.data['limits']
        if not (0 < limits['max_source_bytes'] <= 32 * 1024 * 1024):
            raise CorpusError('原文读取预算超出允许范围。')
        if not (0 < limits['max_output_chars'] <= 6000 and 0 < limits['max_output_lines'] <= 100):
            raise CorpusError('原文输出预算超出允许范围。')
        self.manifest = json.loads(self.frozen(self.corpus['manifest'], self.corpus['manifest_sha256']))
        quality = json.loads(self.frozen(self.pins['quality_config'], self.pins['quality_config_sha256']))
        if quality.get('input_release') != self.corpus['version']:
            raise CorpusError('正式语料和科学图谱的基础版本不一致。')
        self.fingerprint = digest(raw)
        paths = [str(self.path), self.pins['quality_config'], self.pins['quality_baseline'], self.corpus['manifest']]
        self.stamps = {p: self.stamp(p) for p in paths}
        self.assert_current()

    @staticmethod
    def absolute(value):
        if not Path(value).is_absolute() or not Path(value).is_file():
            raise CorpusError('正式原文资源缺失或路径不是绝对路径。')

    @staticmethod
    def stamp(path):
        stat = Path(path).stat()
        return stat.st_size, stat.st_mtime_ns

    @staticmethod
    def frozen(path, expected):
        raw = Path(path).read_bytes()
        if digest(raw) != expected:
            raise CorpusError('正式原文清单或配置指纹不匹配。')
        return raw

    def assert_current(self):
        pointer = json.loads(self.frozen(self.pointer_path, self.pins['pointer_sha256']))
        if (pointer.get('entity_extension', {}).get('release_id') != self.pins['entity_release'] or
                pointer.get('quality_extension', {}).get('release_id') != self.pins['quality_release']):
            raise CorpusError('图谱正式版已经改变，原文工具须显式更新配置。')
        if any(self.stamp(p) != stamp for p, stamp in self.stamps.items()):
            raise CorpusError('正式原文配置或发布资源发生变化。')

    def versions(self):
        return {k: self.pins[k] for k in ('entity_release', 'quality_release')} | {
            'corpus_version': self.corpus['version'], 'profile_fingerprint': self.fingerprint}
