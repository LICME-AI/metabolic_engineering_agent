"""Freeze remotely read display evidence inside the Agent's business database."""
from .client import expected_pins
from .contracts import KnowledgeError, sha256


def freeze_citation(kind, quote, title, paper_id, record_id, extra):
    extra = dict(extra)
    record = extra.pop('_knowledge_record', None)
    original_source = extra.pop('_knowledge_source', None)
    original_evidence = extra.pop('_knowledge_evidence', None)
    snapshot = {'pins': expected_pins().model_dump(), 'kind': kind,
                'quote': quote, 'title': title, 'paper_id': paper_id, 'record_id': record_id}
    from .releases.selection import bound_release
    bundle=bound_release()
    if bundle is not None:snapshot['release_id']=bundle.release_id
    if record is not None:
        snapshot['record'] = record
    if original_evidence is not None:
        snapshot['evidence'] = original_evidence
    if kind in {'chunk', 'source', 'field'}:
        source = {key: extra.get(key) for key in ('case_id', 'start', 'end', 'line_start', 'line_end')}
        source.update(paper_id=paper_id, title=title, text=quote,
                      focus={'start': source['start'], 'end': source['end']},
                      generated_ranges=[], evidence=[], frozen_snapshot=True)
        if extra.get('generated_hint'):
            source['generated_ranges'] = [{'start': source['start'], 'end': source['end']}]
        snapshot['source'] = (dict(original_source) | {'frozen_snapshot': True}) if original_source is not None else source
    elif original_source is not None:
        snapshot['source'] = dict(original_source) | {'frozen_snapshot': True}
    extra['knowledge_snapshot'] = snapshot
    extra['knowledge_snapshot_sha256'] = sha256(snapshot)
    return extra


def replay_citation(detail, extra):
    snapshot = extra['knowledge_snapshot']
    if sha256(snapshot) != extra.get('knowledge_snapshot_sha256'):
        raise KnowledgeError('已保存的知识证据快照哈希不匹配。')
    detail.update({key: snapshot[key] for key in ('source', 'record', 'evidence') if key in snapshot})
    detail['knowledge_versions'] = snapshot['pins']
    if 'release_id' in snapshot:detail['knowledge_release_id']=snapshot['release_id']
    detail['frozen_snapshot'] = True
    return detail
