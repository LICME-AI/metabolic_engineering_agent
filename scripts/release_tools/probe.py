"""Fresh bounded acceptance against a staged worker, including source readback."""
import asyncio
import hmac
import json
import time
from pathlib import Path

import httpx

from app.knowledge.client import KnowledgeClient
from app.knowledge.contracts import API_VERSION, OPERATIONS, CORE_OPERATIONS
from .artifacts import validate_prepared


def read_capabilities(url,token,*,timeout=10,maximum=65536,transport=None):
    async def read():
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(timeout=timeout,trust_env=False,follow_redirects=False,transport=transport) as http:
                async with http.stream('GET',url+'/v1/capabilities',headers={'Authorization':'Bearer '+token}) as response:
                    response.raise_for_status();data=bytearray()
                    async for block in response.aiter_bytes():
                        data.extend(block)
                        if len(data)>maximum:raise ValueError('Worker capabilities exceed the metadata budget')
        return json.loads(data)
    return asyncio.run(read())


def verify_readback(data,path,identity):
    value=data
    for key in path:
        if not isinstance(value,dict):raise ValueError('Known acceptance object is missing')
        value=value.get(key)
    if value!=identity:raise ValueError('Known acceptance object identity differs')


def probe(bundle,worker,*,token):
    config=validate_prepared(Path(worker.config_file).parent,bundle,worker)
    if not hmac.compare_digest(token,config['KNOWLEDGE_API_TOKEN']):raise ValueError('Worker and forwarding credentials differ')
    capabilities=read_capabilities(worker.url,token)
    if (not isinstance(capabilities,dict) or capabilities.get('api_version')!=API_VERSION or
            capabilities.get('pins')!=bundle.pins.model_dump() or capabilities.get('release_id')!=bundle.release_id or
            capabilities.get('read_only') is not True or not CORE_OPERATIONS<=set(capabilities.get('operations',{}))):
        raise ValueError('Worker full identity or capabilities differ from registered release')
    client=KnowledgeClient(worker.url,token,bundle.pins)
    operations={}
    def query(operation,**arguments):
        started=time.monotonic()
        data=client.query(operation,arguments,kb_schema=bundle.pins.demo_schema if operation.startswith(('kb.','library.')) else None)
        operations[operation]={'seconds':round(time.monotonic()-started,3)}
        return data
    query('graph.status')
    graph=query('graph.search',query='glucose',limit=1)
    identity=next((row.get('record_id') for row in graph.get('matched_mentions',[]) if row.get('record_id')),None)
    if not identity or query('graph.record',record_id=identity).get('state')!='found':
        raise ValueError('Pinned graph search/record readback failed')
    query('corpus.status')
    papers=query('corpus.find',query='coumaric',limit=1).get('papers',[])
    if not papers:raise ValueError('Corpus acceptance query found no source')
    passage=query('corpus.read',paper_id=papers[0]['paper_id'],line_from=1,line_to=5)
    if passage.get('state')!='found' or not passage.get('passage',{}).get('source_sha256'):
        raise ValueError('Corpus source checksum/readback failed')
    overview=query('kb.overview')
    query('kb.facets')
    display_papers=query('kb.list_papers')
    selected_paper=next((paper for paper in display_papers if paper.get('source_available',True) and paper.get('case_id')),display_papers[0])
    paper_id=selected_paper['case_id']
    verify_readback(query('kb.get_paper',key=paper_id),('case_id',),paper_id)
    source=query('kb.read_source',paper=paper_id,line_from=1,line_to=5)
    verify_readback(source,('case_id',),paper_id)
    if not source.get('text'):raise ValueError('Known source readback is empty')
    if config.get('KNOWLEDGE_CATALOG_MANIFEST'):
        catalog=json.loads(Path(config['KNOWLEDGE_CATALOG_MANIFEST']).read_bytes())
        record_canary=catalog['record_canary'];source_canary=catalog['source_canary']
        detailed=query('kb.search_chunks',query=record_canary['query'],paper=record_canary['paper_id'],chunk_type='experiment_summary',top_k=20)
        if not any(h.get('record_id')==record_canary['record_id'] for h in detailed['hits']):raise ValueError('All-field search canary failed')
        originals=query('kb.search_chunks',query=source_canary['query'],paper=source_canary['paper_id'],chunk_type='source_passage',top_k=1)
        if not originals['hits'] or not originals['hits'][0].get('source_sha256'):raise ValueError('Original-only source search canary failed')
        query('kb.list_records',limit=1)
        display_records=query('library.browse',featured=True,limit=1)['records']['items']
    else:display_records=query('kb.list_records',limit=1)['items']
    record=query('kb.get_record',record_id=display_records[0]['record_id'])
    verify_readback(record,('record_id',),display_records[0]['record_id'])
    query('kb.search_chunks',query='glucose',top_k=1)
    entities=query('kb.find_entities',q='',limit=1)
    if not entities:raise ValueError('Browse view acceptance has no entity')
    verify_readback(query('kb.get_entity',entity_id=entities[0]['entity_id']),('entity','entity_id'),entities[0]['entity_id'])
    query('kb.find_records_by_entity',name_or_id=entities[0]['entity_id'],limit=1)
    candidates=[item for row in record['rows'] for item in row.get('evidence',[])] or record.get('reported_evidence',[])
    if not candidates:raise ValueError('Known acceptance record has no reported evidence clue')
    evidence=candidates[0]
    evidence_detail=query('kb.get_evidence',evidence_id=evidence['evidence_id'])
    verify_readback(evidence_detail,('evidence','evidence_id'),evidence['evidence_id'])
    verify_readback(evidence_detail,('evidence','quote'),evidence['quote'])
    query('kb.heatmap',group='paper')
    return {'passed':True,'pins':bundle.pins.model_dump(),'operations':operations,
        'browse_counts':overview.get('counts'),'read_only':True,'paid_model_calls':0}
