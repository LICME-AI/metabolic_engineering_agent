"""Read literal matches or line windows from a hash-verified published source."""
from collections import OrderedDict
import bisect
from pathlib import Path
import re

from .scope import CorpusError, digest


class SourceReader:
    def __init__(self, catalog, cache_max_bytes=32*1024*1024):
        self.catalog, self.scope = catalog, catalog.scope
        self.cache = OrderedDict()
        self.cache_max_bytes=cache_max_bytes

    def source(self, paper):
        path = Path(paper['source_path'])
        self.scope.absolute(path)
        stat = path.stat()
        signature = (stat.st_size, stat.st_mtime_ns, paper['source_sha256'])
        cached = self.cache.get(str(path))
        if cached is not None and cached[0] == signature:
            self.cache.move_to_end(str(path))
            return cached[1]
        if stat.st_size > self.scope.data['limits']['max_source_bytes']:
            raise CorpusError('论文原文超过单次读取预算。')
        raw = path.read_bytes()
        if digest(raw) != paper['source_sha256']:
            raise CorpusError('原文SHA-256与固定发布不一致，拒绝返回。')
        text = raw.decode('utf-8')
        self.cache[str(path)] = (signature, text, len(raw))
        while len(self.cache) > 8 or sum(item[2] for item in self.cache.values())>self.cache_max_bytes:
            self.cache.popitem(last=False)
        return text

    @staticmethod
    def sections(lines):
        headings, references = [], False
        for number, line in enumerate(lines, 1):
            match = re.match(r'^\s{0,3}#{1,6}\s+(.+)', line)
            if match:
                title = match[1].strip()
                if title.upper().startswith('SOURCE ASSET'):
                    references = False
                elif re.match(r'^(?:\d+[.\s]*)?(?:references|bibliography|参考文献)\b', title, re.I):
                    references = True
                else:
                    references = False
                headings.append({'line': number, 'title': title[:180], 'reference_section': references})
        return headings

    def read(self, paper_id, query=None, line_from=None, line_to=None, start=None):
        self.scope.assert_current()
        paper = self.catalog.resolve(paper_id)
        if query is not None and (not isinstance(query, str) or not 1 <= len(query.strip()) <= 160):
            raise CorpusError('论文内关键词应为1至160字的原文词语。')
        if query is not None and (line_from is not None or line_to is not None):
            raise CorpusError('请分别使用论文内关键词查询或行号窗口。')
        if line_to is not None and line_from is None:
            raise CorpusError('行号终点需要同时指定起点。')
        if start is not None and (query is not None or line_from is not None or line_to is not None):
            raise CorpusError('字符起点与关键词/行号不能混用。')
        text = self.source(paper)
        lines = text.splitlines(keepends=True) or ['']
        starts, offset = [], 0
        for line in lines:
            starts.append(offset)
            offset += len(line)
        headings = self.sections(lines)
        matches = []
        if query is not None:
            for match in re.finditer(re.escape(query.strip()), text, re.I):
                number = bisect.bisect_right(starts, match.start())
                section = next((h for h in reversed(headings) if h['line'] <= number), {})
                matches.append({'line': number, 'section': section.get('title'),
                                'reference_section': section.get('reference_section', False)})
                if len(matches) == 20:
                    break
            if not matches:
                self.scope.assert_current()
                return {'state': 'no_literal_match', 'versions': self.scope.versions(),
                        'paper': self.catalog.summary(paper), 'matches': [], 'used': {'vector': False},
                        'caveat': '所读论文中没有这个字面词语；可换别名或使用行号阅读，不能推断没有相关实验。'}
            focus = next((m for m in matches if not m['reference_section']), matches[0])
            line_from = max(1, focus['line'] - 8)
            line_to = line_from + 49
        if start is not None:
            if type(start) is not int or not 0 <= start < len(text):
                raise CorpusError('字符起点不在原文范围内。')
            line_from = bisect.bisect_right(starts, start)
        line_from = 1 if line_from is None else line_from
        line_to = line_from + 79 if line_to is None else line_to
        if (type(line_from) is not int or type(line_to) is not int or
                not 1 <= line_from <= len(lines) or line_to < line_from or
                line_to - line_from + 1 > self.scope.data['limits']['max_output_lines']):
            raise CorpusError('行号窗口无效或超过100行预算。')
        line_to = min(line_to, len(lines))
        start = starts[line_from-1] if start is None else start
        end = min(len(text), starts[line_to] if line_to < len(lines) else len(text),
                  start + self.scope.data['limits']['max_output_chars'])
        excerpt = text[start:end]
        last_line = bisect.bisect_right(starts, max(start, end-1))
        section = next((h for h in reversed(headings) if h['line'] <= line_from), {})
        if query is not None and focus['reference_section']:
            section = {'reference_section': True}
        role = 'reference_section' if section.get('reference_section') else 'unclassified_source_passage'
        # Reject no content; a real empty file is not evidence.
        if not excerpt.strip():
            raise CorpusError('指定原文窗口为空。')
        self.scope.assert_current()
        passage = self.catalog.summary(paper) | {'text': excerpt, 'start': start, 'end': end,
            'line_start': line_from, 'line_end': last_line, 'total_lines': len(lines), 'total_chars': len(text),
            'source_sha256': paper['source_sha256'], 'source_verified': True,
            'chunk_id': 'source_' + digest((paper['source_sha256'] + ':' + str(start) + ':' + str(end)).encode())[:24],
            'chunk_hash': digest(excerpt.encode()), 'source_kind': 'published_source_text',
            'evidence_role': role, 'scientific_status': 'not_independently_scientifically_accepted'}
        return {'state': 'found', 'versions': self.scope.versions(), 'passage': passage,
                'matches': matches, 'matches_limited_to': 20, 'outline': headings[:80],
                'next_line': last_line + 1 if end < len(text) and end in starts else None,
                'next_start': end if end < len(text) else None,
                'used': {'vector': False, 'source_hash_verification': True}}
