"""Authenticated full-library view; UI and Agent share the same immutable worker."""
from fastapi import APIRouter,Depends,Query
from ..security import current_user
from ..knowledge.releases.selection import release_dependency
from ..knowledge.client import KnowledgeClient
from ..kb.dataset import current_schema

router=APIRouter(prefix='/api/library',tags=['library'],dependencies=[Depends(current_user),Depends(release_dependency)])


@router.get('/browse')
def browse(search_type:str=Query('all',pattern='^(all|records|source)$'),q:str|None=Query(None,max_length=200),host:str|None=Query(None,max_length=200),product:str|None=Query(None,max_length=200),
           paper:str|None=Query(None,max_length=200),featured:bool=False,paper_offset:int=Query(0,ge=0,le=100000),
           record_offset:int=Query(0,ge=0,le=1000000),limit:int=Query(20,ge=1,le=50)):
    return KnowledgeClient.configured().query('library.browse',dict(search_type=search_type,q=q,host=host,product=product,paper=paper,featured=featured,
        paper_offset=paper_offset,record_offset=record_offset,limit=limit),kb_schema=current_schema())


@router.get('/papers')
def papers(q:str=Query(...,min_length=1,max_length=160),host:str|None=Query(None,max_length=200),
           product:str|None=Query(None,max_length=200),featured:bool=False,offset:int=Query(0,ge=0,le=100000)):
    result=KnowledgeClient.configured().query('library.browse',dict(
        paper='title:'+q, host=host,product=product,featured=featured,paper_offset=offset,limit=20),kb_schema=current_schema())
    if not result.get('paper_selector'):
        from fastapi import HTTPException
        raise HTTPException(409,'该版本不提供文献标题筛选。')
    return result['papers']


@router.get('/record/{identity}')
def record(identity:str):return KnowledgeClient.configured().query('kb.get_record',{'record_id':identity},kb_schema=current_schema())


@router.get('/source')
def source(paper_id:str=Query(min_length=1,max_length=200),query:str|None=Query(None,max_length=160),start:int|None=Query(None,ge=0)):
    return KnowledgeClient.configured().query('corpus.read',dict(paper_id=paper_id,query=query,start=start))


@router.get('/evidence/{identity}')
def evidence(identity:str):return KnowledgeClient.configured().query('kb.get_evidence',{'evidence_id':identity},kb_schema=current_schema())
