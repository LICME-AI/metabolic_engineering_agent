"""Recover text by source ID and verify its frozen membership, bytes and spans."""
from collections import OrderedDict
import json
from pathlib import Path
import sqlite3

from .contracts import SemanticError, chunk_hash


def readonly(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    db.execute('PRAGMA query_only=ON')
    db.execute('PRAGMA cache_size=-16384')
    return db


class EvidenceStore:
    def __init__(self, scope):
        self.scope = scope
        manifest = json.loads(Path(scope.corpus['manifest']).read_text())
        self.papers = {p['paper_id']: {k: p.get(k) for k in
                      ['source_sha256', 'source_path', 'title', 'case_id']} for p in manifest['papers']}
        self.batches = set(manifest['evidence_batches'])
        self.lookup = readonly(scope.corpus['lookup'])
        self.baseline = readonly(scope.pins['quality_baseline'])
        self.sources = OrderedDict()

    def close(self):
        self.lookup.close()
        self.baseline.close()

    def in_published_papers(self, paper):
        return bool(self.baseline.execute('SELECT 1 FROM papers WHERE id=?', (paper,)).fetchone())

    def payload(self, identity):
        row = self.lookup.execute('SELECT payload FROM chunks WHERE rag_chunk_id=?', (identity,)).fetchone()
        if row is None:
            raise SemanticError('已发布向量命中缺少配套原文片段，拒绝返回。')
        return json.loads(row[0])

    def source(self, paper):
        path, expected = paper['source_path'], paper['source_sha256']
        stat = Path(path).stat()
        signature = (stat.st_size, stat.st_mtime_ns, expected)
        cached = self.sources.get(path)
        if cached is not None and cached[0] == signature:
            self.sources.move_to_end(path)
            return cached[1]
        if stat.st_size > self.scope.data['limits']['max_source_bytes']:
            raise SemanticError('命中的原文超过单次读取预算。')
        raw = Path(path).read_bytes()
        import hashlib
        if hashlib.sha256(raw).hexdigest() != expected:
            raise SemanticError('冻结原文 SHA-256 不匹配，拒绝返回。')
        text = raw.decode('utf-8')
        self.sources[path] = (signature, text)
        while len(self.sources) > 16:
            self.sources.popitem(last=False)
        return text

    def recover(self, node):
        chunk = self.payload(node['rag_chunk_id'])
        if chunk['rag_chunk_id'] != node['rag_chunk_id']:
            raise SemanticError('命中编号与原文载荷编号不一致。')
        meta = chunk['metadata']
        paper_id = meta['paper_id']
        paper = self.papers.get(paper_id)
        if paper is None or not self.in_published_papers(paper_id):
            raise SemanticError('命中论文不属于当前固定发布语料。')
        model = self.scope.model
        expected = (model['model_id'], model['revision'], model['dimension'])
        if ((chunk['embedding_model'], meta['model_revision'], chunk['embedding_dim']) != expected or
                (node['model'], node['revision'], node['dimension']) != expected):
            raise SemanticError('命中文档模型修订或维度与问题编码不匹配。')
        if (chunk['import_run_id'] not in self.batches or node['corpus_version'] != chunk['import_run_id'] or
                node['paper_id'] != paper_id or meta['source_sha256'] != paper['source_sha256']):
            raise SemanticError('命中文档的批次、论文或来源版本不匹配。')
        if chunk['chunk_type'] != 'source_passage' or node['chunk_type'] != 'source_passage':
            raise SemanticError('该命中不是可回查原文片段。')
        if chunk_hash(chunk) != chunk['chunk_hash'] or chunk['chunk_hash'] != node['chunk_hash']:
            raise SemanticError('向量与原文片段内容指纹不一致。')
        intervals = meta.get('source_intervals') or []
        text = self.source(paper)
        if not intervals or any(not (0 <= x['start'] < x['end'] <= len(text)) for x in intervals):
            raise SemanticError('原文区间缺失或越界。')
        pieces = [text[x['start']:x['end']] for x in intervals]
        if ' '.join(' '.join(pieces).split()) != ' '.join(chunk['chunk_text'].split()):
            raise SemanticError('片段文字不能与冻结原文区间一致回查。')
        assets = meta.get('source_assets') or []
        if any('generated' in str(a.get('kind', '')).lower() for a in assets):
            raise SemanticError('生成的解释不能作为原始证据返回。')
        start, end = min(x['start'] for x in intervals), max(x['end'] for x in intervals)
        return {'chunk_id': chunk['rag_chunk_id'], 'paper_id': paper_id,
                'case_id': meta.get('article_case_id'), 'title': paper['title'] or paper_id,
                'text': chunk['chunk_text'], 'intervals': intervals, 'start': start, 'end': end,
                'line_start': text.count('\n', 0, start) + 1, 'line_end': text.count('\n', 0, end) + 1,
                'total_chars': len(text), 'total_lines': text.count('\n') + 1,
                'source_sha256': paper['source_sha256'], 'chunk_hash': chunk['chunk_hash'],
                'source_kind': assets[0].get('kind') if assets else 'frozen_source_text',
                'source_verified': True, 'scientific_status': 'not_independently_scientifically_accepted',
                'evidence_role': 'unclassified_source_passage',
                'similarity': node.get('score'), 'model': model['model_id'], 'revision': model['revision'],
                'dimension': model['dimension'], 'corpus_batch': chunk['import_run_id']}
