"""Versioned display schemas; public legacy data and references remain intact."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import re

from sqlalchemy import text

from ..config import get_settings
from ..db import SessionLocal

_schema = ContextVar('knowledge_schema', default=None)
_legacy = ContextVar('legacy_knowledge_fallback', default=True)
TABLES = {'kb_meta', 'kb_papers', 'kb_records', 'kb_field_evidence', 'kb_chunks', 'kb_source_roles',
          'kb_entities', 'kb_entity_links', 'kb_assertions', 'kb_experiment_links'}


def schema_name(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:public|demo_[a-z0-9_]{1,57})', value):
        raise ValueError('Unsupported knowledge dataset schema')
    return value


def current_schema():
    explicit=_schema.get()
    if explicit:return schema_name(explicit)
    from ..knowledge.releases.selection import selected_release
    selected=selected_release()
    return schema_name(selected.pins.demo_schema if selected is not None else get_settings().demo_kb_schema)


@contextmanager
def legacy_read_scope(allowed):
    token=_legacy.set(allowed)
    try:yield
    finally:_legacy.reset(token)


@contextmanager
def use_dataset(value):
    token = _schema.set(schema_name(value))
    try:
        yield
    finally:
        _schema.reset(token)


@contextmanager
def read_session(schema):
    schema = schema_name(schema)
    with SessionLocal() as db:
        if schema != 'public':
            names = set(db.execute(text('SELECT table_name FROM information_schema.tables WHERE table_schema=:s'),
                                   {'s': schema}).scalars())
            if not TABLES <= names:
                raise RuntimeError('Curated knowledge dataset is incomplete; refusing fallback to sample data')
        db.execute(text('SET LOCAL search_path TO "' + schema + '", public'))
        db.execute(text('SET LOCAL transaction_read_only = on'))
        if schema != 'public' and not db.execute(text("SELECT value FROM kb_meta WHERE key='install_receipt'")).scalar():
            raise RuntimeError('Curated dataset has no completed installation receipt')
        db.info['knowledge_schema'] = schema
        yield db


def routed(function):
    @wraps(function)
    def call(_db, *args, **kwargs):
        schema = current_schema()
        from ..knowledge.client import KnowledgeClient, remote_enabled
        if remote_enabled():
            from inspect import signature
            arguments = signature(function).bind(_db, *args, **kwargs)
            arguments.apply_defaults()
            values = dict(arguments.arguments)
            values.pop('db')
            return KnowledgeClient.configured().query('kb.' + function.__name__, values, kb_schema=schema)
        selected_schema = schema
        with use_dataset(schema), read_session(schema) as db:
            result = function(db, *args, **kwargs)
        if _legacy.get() and result is None and schema != 'public' and function.__name__ in {
                'get_record', 'get_paper', 'read_source', 'get_evidence', 'get_entity'}:
            with use_dataset('public'), read_session('public') as db:
                result = function(db, *args, **kwargs)
            selected_schema = 'public'
        if isinstance(result, dict):
            result.setdefault('_kb_schema', selected_schema)
        return result
    return call
