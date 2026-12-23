"""Bounded literal discovery over published paper metadata, not full-text search."""
import re
import sqlite3
from pathlib import Path

from .scope import CorpusError


def normalize(text):
    return ' '.join(re.findall(r'[^\W_]+', text.casefold(), re.UNICODE))


class PaperCatalog:
    def __init__(self, scope):
        self.scope = scope
        uri = Path(scope.pins['quality_baseline']).resolve().as_uri() + '?mode=ro'
        with sqlite3.connect(uri, uri=True, timeout=5) as db:
            db.execute('PRAGMA query_only=ON')
            published = {row[0] for row in db.execute('SELECT id FROM papers')}
        self.papers = {}
        self.identifiers = {}
        self.searchable = []
        for raw in scope.manifest['papers']:
            if raw['paper_id'] not in published:
                continue
            paper = {k: raw.get(k) for k in ('paper_id', 'canonical_paper_id', 'case_id', 'title',
                                            'source_path', 'source_sha256')}
            self.papers[paper['paper_id']] = paper
            for value in (paper['paper_id'], paper['canonical_paper_id'], paper['case_id']):
                if value:
                    self.identifiers.setdefault(value.casefold(), set()).add(paper['paper_id'])
            haystack = normalize(' '.join(str(paper[k] or '') for k in ('title', 'paper_id', 'case_id')))
            self.searchable.append((paper['paper_id'], haystack))

    @staticmethod
    def summary(paper):
        return {k: paper[k] for k in ('paper_id', 'case_id', 'title')}

    def resolve(self, identifier):
        if not isinstance(identifier, str) or not 1 <= len(identifier) <= 200:
            raise CorpusError('请使用查询工具返回的论文编号。')
        matches = self.identifiers.get(identifier.casefold(), set())
        if len(matches) != 1:
            raise CorpusError('论文未属于当前发布交集，或编号存在歧义；请先查明paper_id。')
        return self.papers[next(iter(matches))]

    def find(self, query, limit=5, offset=0):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise CorpusError('请提供1至200字的英文标题关键词、DOI或论文编号。')
        if type(limit) is not int or not 1 <= limit <= 10 or type(offset) is not int or not 0 <= offset <= 500:
            raise CorpusError('论文发现的分页参数超出预算。')
        terms = list(dict.fromkeys(normalize(query).split()))
        if not terms or len(terms) > 12:
            raise CorpusError('请将问题拆成不超过12个标题关键词。')
        self.scope.assert_current()
        exact = self.identifiers.get(query.strip().casefold(), set())
        ids = sorted(exact) if exact else [pid for pid, text in self.searchable if all(t in text for t in terms)]
        self.scope.assert_current()
        return {'versions': self.scope.versions(), 'papers': [self.summary(self.papers[p]) for p in ids[offset:offset+limit]],
                'matched_metadata_count': len(ids), 'eligible_paper_count': len(self.papers),
                'offset': offset, 'has_more': len(ids) > offset + limit,
                'scope': 'published_paper_metadata_only', 'used': {'vector': False, 'full_text': False},
                'caveat': '仅按标题/标识符发现论文，不代表正文证据；无命中不能说明全库没有研究。'}
