"""Explicit request/run binding; active metadata is used only at a new boundary."""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import logging
import time

from fastapi import HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
import httpx

from ..contracts import MAX_REQUEST_BYTES, KnowledgeError
from .models import Bundle, ID
from .diagnostics import safe_traceback

_unbound=object()
_selection=ContextVar('knowledge_release',default=_unbound)


@contextmanager
def release_scope(bundle):
    token=_selection.set(bundle)
    try:yield bundle
    finally:_selection.reset(token)


def bound_release():
    value=_selection.get()
    return None if value is _unbound else value


def fetch_release(identity=None):
    from ...config import get_settings
    from ..client import validate_endpoint, validate_token
    settings=get_settings()
    url=validate_endpoint(settings.knowledge_api_url)
    token=validate_token(settings.knowledge_api_token)
    if identity is not None and not ID.fullmatch(identity):raise KnowledgeError('知识版本编号无效。')
    deadline=time.monotonic()+10
    with httpx.Client(trust_env=False,follow_redirects=False,timeout=10) as client:
        with client.stream('GET',url+'/v2/releases/'+(identity or 'active'),headers={'Authorization':'Bearer '+token}) as response:
            if response.status_code!=200:raise KnowledgeError('当前生产知识版本不可用。')
            data=bytearray()
            for chunk in response.iter_bytes():
                if time.monotonic()>deadline:raise KnowledgeError('知识版本元数据读取超时。')
                data.extend(chunk)
                if len(data)>MAX_REQUEST_BYTES:raise KnowledgeError('知识版本元数据超过预算。')
    bundle=Bundle.verified(json.loads(data))
    if identity is not None and bundle.release_id!=identity:raise KnowledgeError('知识版本身份不匹配。')
    return bundle


def fetch_active():
    return fetch_release()


def selected_release():
    selection=_selection.get()
    if selection is not _unbound:return selection
    from ...config import get_settings
    if get_settings().knowledge_release_mode!='registry':return None
    return fetch_active()


async def release_dependency(request: Request, response: Response):
    from ...config import get_settings
    try:
        bundle=(await run_in_threadpool(fetch_release,request.headers.get('X-Knowledge-Release'))
                if get_settings().knowledge_release_mode=='registry' else None)
    except (KnowledgeError,httpx.HTTPError,ValueError,TypeError,OSError) as error:
        logging.getLogger(__name__).error('Knowledge release selection failed:\n%s',safe_traceback(error))
        raise HTTPException(503,'指定的知识版本暂时不可用，请稍后重试。') from error
    with release_scope(bundle):
        if bundle is not None:response.headers['X-Knowledge-Release']=bundle.release_id
        yield bundle


def citation_identity(kind, ref_id, extra):
    bundle=bound_release()
    if bundle is None or kind not in {'stats','chunk','source','field','record','entity','neo4j'}:return ref_id,extra
    extra=dict(extra,original_ref_id=ref_id,knowledge_release_id=bundle.release_id)
    return bundle.release_id+'|'+hashlib.sha256(ref_id.encode()).hexdigest(),extra
