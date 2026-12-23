"""Bounded Neo4j vector reads; no publishing or GraphStore constructors."""
from pathlib import Path
import re

from .contracts import SemanticError, vector_valid
from .evidence import EvidenceStore


PROJECTION = ('n.rag_chunk_id AS rag_chunk_id,n.paper_id AS paper_id,n.chunk_hash AS chunk_hash,'
              'n.embedding_model AS model,n.model_revision AS revision,n.embedding_dim AS dimension,'
              'n.chunk_type AS chunk_type,n.corpus_version AS corpus_version')


class GraphRetriever:
    def __init__(self, scope):
        from neo4j import GraphDatabase
        self.scope = scope
        self.store = EvidenceStore(scope)
        user, password = Path(scope.neo4j['auth_file']).read_text().strip().split('/', 1)
        self.password = password
        self.driver = GraphDatabase.driver(scope.neo4j['uri'], auth=(user, password), connection_timeout=5)
        self.label = scope.corpus['label']
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', self.label):
            raise SemanticError('不合法的固定向量标签。')
        index = self.query("SHOW INDEXES YIELD name,type,state,labelsOrTypes,properties,options "
            "WHERE name=$name RETURN type,state,labelsOrTypes,properties,options",
            {'name': scope.corpus['index_name']})
        if (len(index) != 1 or index[0]['type'] != 'VECTOR' or index[0]['state'] != 'ONLINE' or
                index[0]['labelsOrTypes'] != [self.label] or index[0]['properties'] != ['embedding'] or
                index[0]['options']['indexConfig'].get('vector.dimensions') != scope.model['dimension'] or
                index[0]['options']['indexConfig'].get('vector.similarity_function', '').lower() != 'cosine'):
            raise SemanticError('固定向量索引未上线或其标签、属性、维度与协议不符。')

    def query(self, cypher, params=None):
        from neo4j import READ_ACCESS
        with self.driver.session(database=self.scope.neo4j['database'], default_access_mode=READ_ACCESS) as session:
            with session.begin_transaction(timeout=self.scope.data['limits']['transaction_seconds'],
                    metadata={'task': 'metabolic_agent_pinned_semantic_read'}) as tx:
                response = tx.run(cypher, params or {})
                rows = response.data()
                if response.consume().counters.contains_updates:
                    raise SemanticError('只读检索出现更新计数，事务已拒绝。')
                tx.rollback()
                return rows

    def read(self, identity, include_vector=False):
        self.scope.assert_current()
        if not re.fullmatch(r'rag_[A-Za-z0-9_-]{1,100}', identity):
            raise SemanticError('必须使用检索返回的片段编号。')
        suffix = ',n.embedding AS embedding' if include_vector else ''
        rows = self.query('MATCH(n:`' + self.label + '` {rag_chunk_id:$id}) RETURN ' + PROJECTION + suffix,
                          {'id': identity})
        if not rows:
            return {'versions': self.scope.versions(), 'state': 'not_found', 'chunk_id': identity}
        passage = self.store.recover(rows[0])
        self.scope.assert_current()
        result = {'versions': self.scope.versions(), 'state': 'found', 'passage': passage}
        if include_vector:
            result['embedding'] = rows[0]['embedding']
        return result

    def search(self, vector, limit=5, paper_id=None):
        self.scope.assert_current()
        vector_valid(vector, self.scope.model['dimension'])
        if type(limit) is not int or not 1 <= limit <= 5:
            raise SemanticError('语义检索一次最多返回 5 条原文。')
        if paper_id is not None and (not isinstance(paper_id, str) or not 1 <= len(paper_id) <= 200):
            raise SemanticError('论文筛选标识不合法。')
        count = self.scope.data['limits']['candidate_count']
        rows = self.query('CALL db.index.vector.queryNodes($index,$k,$vector) YIELD node,score '
            'WITH node AS n,score WHERE n.chunk_type="source_passage" RETURN ' + PROJECTION + ',score',
            {'index': self.scope.corpus['index_name'], 'k': count, 'vector': vector})
        hits, excluded = [], {'outside_corpus_batch': 0, 'outside_published_paper': 0, 'paper_filter': 0}
        seen = set()
        inspected = 0
        for node in rows:
            inspected += 1
            if node['corpus_version'] not in self.store.batches:
                excluded['outside_corpus_batch'] += 1
                continue
            if node['paper_id'] not in self.store.papers or not self.store.in_published_papers(node['paper_id']):
                excluded['outside_published_paper'] += 1
                continue
            if paper_id and node['paper_id'] != paper_id:
                excluded['paper_filter'] += 1
                continue
            if node['rag_chunk_id'] in seen:
                continue
            passage = self.store.recover(node)
            hits.append(passage)
            seen.add(node['rag_chunk_id'])
            if len(hits) >= limit:
                break
        self.scope.assert_current()
        return {'versions': self.scope.versions(), 'hits': hits, 'candidate_count': len(rows),
                'inspected_count': inspected,
                'excluded': excluded, 'scope': 'bounded_candidates_not_exhaustive_corpus_search'}

    def close(self):
        self.driver.close()
        self.store.close()
