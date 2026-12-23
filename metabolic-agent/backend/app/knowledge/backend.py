"""Route evidence reads without changing local citation registration."""
from .client import KnowledgeClient, remote_enabled


def graph_status(config):
    if remote_enabled():
        return KnowledgeClient.configured().query('graph.status')
    from ..neo4j.client import GraphClient
    return GraphClient(config).status()


def graph_search(config, query, limit=3, kind=None, taxon=None, paper_offset=0):
    if remote_enabled():
        return KnowledgeClient.configured().query('graph.search', dict(
            query=query, limit=limit, kind=kind, taxon=taxon, paper_offset=paper_offset))
    from ..neo4j.client import GraphClient
    return GraphClient(config).search(query, limit, kind, taxon, paper_offset)


def graph_record(config, record_id):
    if remote_enabled():
        return KnowledgeClient.configured().query('graph.record', {'record_id': record_id})
    from ..neo4j.records import read_record
    return read_record(config, record_id)


class RemoteCorpus:
    def find(self, query, limit=5, offset=0):
        return KnowledgeClient.configured().query('corpus.find', dict(query=query, limit=limit, offset=offset))

    def read(self, paper_id, query=None, line_from=None, line_to=None, start=None):
        return KnowledgeClient.configured().query('corpus.read', dict(
            paper_id=paper_id, query=query, line_from=line_from, line_to=line_to, start=start))
