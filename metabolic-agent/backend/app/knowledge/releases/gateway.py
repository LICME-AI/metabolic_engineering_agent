"""Read-only version routing; publication is a local operator operation only."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import Response
import httpx
from pydantic import ValidationError

from ..contracts import API_VERSION, MAX_REQUEST_BYTES, Query, OPERATIONS, canonical, sha256
from .diagnostics import safe_traceback

log = logging.getLogger(__name__)


def create_gateway(registry, token, *, transport=None, timeout=40, max_response_bytes=1048576):
    if not isinstance(token,str) or len(token)<32 or not token.isascii() or any(c.isspace() for c in token):
        raise ValueError('A controlled knowledge service credential is required')
    if not 0<timeout<=45 or not 4096<=max_response_bytes<=2097152:
        raise ValueError('Knowledge gateway budgets are invalid')
    app = FastAPI(title='Versioned knowledge gateway',docs_url=None,redoc_url=None,openapi_url=None)

    def authorize(request: Request):
        value = request.headers.get('Authorization','')
        if not hmac.compare_digest(value.encode(),('Bearer '+token).encode()):
            raise HTTPException(401,'Service authentication required')

    @app.get('/health')
    def health():
        return {'state':'running','api_version':API_VERSION,'transport_version':2,'readiness':'use_authenticated_query'}

    @app.get('/v2/releases/active',dependencies=[Depends(authorize)])
    def active():
        try:return Response(canonical(registry.active().model_dump()),media_type='application/json',headers={'Cache-Control':'no-store'})
        except (ValueError,OSError,KeyError) as error:
            log.error('Active release unavailable:\n%s',safe_traceback(error))
            raise HTTPException(503,'No validated production knowledge release is available') from error

    @app.get('/v2/releases/{identity}',dependencies=[Depends(authorize)])
    def retained(identity: str):
        try:return Response(canonical(registry.public(identity).model_dump()),media_type='application/json',headers={'Cache-Control':'no-store'})
        except (ValueError,OSError,KeyError) as error:
            log.error('Retained release unavailable:\n%s',safe_traceback(error))
            raise HTTPException(409,'Requested release is not a published retained version') from error

    @app.get('/v1/capabilities',dependencies=[Depends(authorize)])
    async def capabilities():
        try:
            bundle=registry.active();worker=registry.worker(bundle.release_id)
            async with httpx.AsyncClient(trust_env=False,follow_redirects=False,timeout=10,transport=transport) as client:
                async with asyncio.timeout(10):
                    async with client.stream('GET',worker.url+'/v1/capabilities',headers={'Authorization':'Bearer '+token}) as response:
                        if response.status_code!=200:raise ValueError('Worker capabilities unavailable')
                        data=bytearray()
                        async for block in response.aiter_bytes():
                            data.extend(block)
                            if len(data)>65536:raise ValueError('Capabilities exceed budget')
            value=json.loads(data)
            if value.get('pins')!=bundle.pins.model_dump() or value.get('release_id')!=bundle.release_id or value.get('read_only') is not True:
                raise ValueError('Worker capability identity differs')
            return value
        except (ValueError,OSError,httpx.HTTPError,TimeoutError) as error:
            log.error('Capabilities unavailable:\n%s',safe_traceback(error))
            raise HTTPException(503,'Knowledge release capabilities unavailable') from error

    async def forward(request, version):
        raw=bytearray()
        try:
            async with asyncio.timeout(10):
                async for block in request.stream():
                    raw.extend(block)
                    if len(raw)>MAX_REQUEST_BYTES:raise HTTPException(413,'Knowledge request exceeds budget')
        except TimeoutError as error:raise HTTPException(408,'Knowledge request body timed out') from error
        try:
            envelope=json.loads(raw)
            if not isinstance(envelope,dict):raise ValueError('Query envelope must be an object')
            identity=envelope.pop('release_id',None) if version==2 else None
            if version==2 and not isinstance(identity,str):raise ValueError('Versioned request requires a release identity')
            query=Query.model_validate(envelope)
        except (ValueError,ValidationError) as error:raise HTTPException(422,'Invalid knowledge query') from error
        try:
            bundle=registry.public(identity) if version==2 else registry.for_pins(query.pins)
            if query.pins.model_dump()!=bundle.pins.model_dump():raise ValueError('Requested pins do not identify the release')
            if version==2 and query.operation.startswith(('kb.','library.')) and query.kb_schema not in {None,bundle.pins.demo_schema}:
                raise ValueError('Versioned reads must use the selected immutable view')
            query=query.model_copy(update={'strict_view':version==2})
            worker=registry.worker(bundle.release_id)
        except (ValueError,OSError,KeyError) as error:
            log.error('Release routing rejected:\n%s',safe_traceback(error))
            raise HTTPException(409,'Requested knowledge release or pins are unavailable') from error
        try:
            async with asyncio.timeout(timeout):
                async with httpx.AsyncClient(trust_env=False,follow_redirects=False,timeout=timeout,transport=transport) as client:
                    async with client.stream('POST',worker.url+'/v1/query',content=canonical(query.model_dump()),
                        headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'}) as response:
                        if 300<=response.status_code<400:raise ValueError('Worker redirects are not allowed')
                        if response.status_code!=200:
                            raise HTTPException(response.status_code if 400<=response.status_code<=599 else 502,
                                'Selected knowledge worker could not complete the query',headers={'Retry-After':'2'} if response.status_code==503 else None)
                        content=bytearray()
                        async for block in response.aiter_bytes():
                            content.extend(block)
                            if len(content)>max_response_bytes:raise HTTPException(413,'Knowledge response exceeds budget')
            value=json.loads(content)
            if (not isinstance(value,dict) or value.get('api_version')!=API_VERSION or
                    value.get('operation')!=query.operation or value.get('pins')!=bundle.pins.model_dump() or
                    value.get('requested_schema')!=query.kb_schema or 'data' not in value or
                    value.get('release_id')!=bundle.release_id or
                    value.get('sha256')!=sha256(value['data'])):
                raise ValueError('Worker response failed the fixed-release contract')
            if version==1:value.pop('release_id',None)
            result=canonical(value)
            if len(result)>max_response_bytes:raise HTTPException(413,'Knowledge response exceeds budget')
            return Response(result,media_type='application/json',headers={'Cache-Control':'no-store','X-Knowledge-Release':bundle.release_id})
        except HTTPException:raise
        except (ValueError,httpx.HTTPError,TimeoutError) as error:
            log.error('Selected knowledge worker failed:\n%s',safe_traceback(error))
            raise HTTPException(502,'Selected knowledge worker failed its fixed-release contract') from error

    @app.post('/v1/query',dependencies=[Depends(authorize)])
    async def legacy(request: Request):return await forward(request,1)

    @app.post('/v2/query',dependencies=[Depends(authorize)])
    async def versioned(request: Request):return await forward(request,2)

    return app
