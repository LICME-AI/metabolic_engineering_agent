"""Independent service: no chat lifespan, accounts, KB import or schema initialization."""
from __future__ import annotations

import asyncio
import hmac
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from .contracts import API_VERSION, MAX_REQUEST_BYTES, OPERATIONS, KnowledgeError, Query, canonical
from .releases.diagnostics import safe_traceback

log = logging.getLogger(__name__)


def create_app(token: str, service, *, max_response_bytes=1048576):
    if not isinstance(token, str) or len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
        raise KnowledgeError('知识服务 token 至少为 32 个无空白 ASCII 字符。')
    @asynccontextmanager
    async def lifespan(app):
        try:yield
        finally:
            close=getattr(service,'close',None)
            if close is not None:close()
    app = FastAPI(title='Metabolic Knowledge API', docs_url=None, redoc_url=None, openapi_url=None,lifespan=lifespan)
    slots = threading.BoundedSemaphore(2)

    def authorize(request: Request):
        supplied = request.headers.get('Authorization', '')
        if not hmac.compare_digest(supplied.encode(), ('Bearer ' + token).encode()):
            raise HTTPException(401, 'Service authentication required', headers={'WWW-Authenticate': 'Bearer'})

    @app.get('/health')
    def health():
        return {'state': 'running', 'api_version': API_VERSION, 'readiness': 'use_authenticated_query'}

    @app.get('/v1/capabilities', dependencies=[Depends(authorize)])
    def capabilities():
        return {'api_version': API_VERSION, 'pins': service.pins.model_dump(), 'read_only': True,
                'release_id':getattr(service,'release_id',None),
                'operations': {name: model.model_json_schema() for name, model in OPERATIONS.items()}}

    def execute(query):
        if not slots.acquire(blocking=False):
            raise HTTPException(503, 'Knowledge service busy', headers={'Retry-After': '2'})
        try:
            data=service.execute(query)
            if getattr(service,'release_id',None) is not None:data['release_id']=service.release_id
            result = canonical(data)
            if len(result) > max_response_bytes:
                raise HTTPException(413, 'Knowledge response exceeds budget; narrow the query')
            return Response(result, media_type='application/json', headers={'Cache-Control': 'no-store'})
        except ValidationError as exc:
            log.error('Knowledge arguments rejected:\n%s', safe_traceback(exc))
            raise HTTPException(422, 'Invalid knowledge query arguments') from exc
        except HTTPException:
            raise
        except Exception as exc:
            log.error('Knowledge read failed:\n%s', safe_traceback(exc))
            raise HTTPException(503, 'Knowledge unavailable or version check failed') from exc
        finally:
            slots.release()

    @app.post('/v1/query', dependencies=[Depends(authorize)])
    async def query(request: Request):
        data = bytearray()
        try:
            async with asyncio.timeout(10):
                async for block in request.stream():
                    data.extend(block)
                    if len(data) > MAX_REQUEST_BYTES:
                        raise HTTPException(413, 'Knowledge request exceeds budget')
        except TimeoutError as exc:
            log.error('Knowledge request body timed out:\n%s', safe_traceback(exc))
            raise HTTPException(408, 'Knowledge request body timed out') from exc
        try:
            body = Query.model_validate_json(data)
        except ValidationError as exc:
            log.error('Knowledge request rejected:\n%s', safe_traceback(exc))
            raise HTTPException(422, 'Invalid knowledge query') from exc
        return await run_in_threadpool(execute, body)

    return app
