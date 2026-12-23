"""Filesystem publication: immutable entries, a serial operator and atomic pointer."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import tempfile

from .models import Bundle, Worker, ID


def private_json(path, value, *, exclusive=True):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if exclusive else os.O_TRUNC)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())


def read_json(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('Release metadata is missing, redirected or too large')
    return json.loads(path.read_bytes())


class Registry:
    def __init__(self, root, *, create=True):
        self.root = Path(root)
        if create:self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink() or self.root.stat().st_mode & 0o077:
            raise ValueError('Release registry must be a private directory')

    @contextmanager
    def lock(self):
        with (self.root / 'operator.lock').open('a+b') as stream:
            os.chmod(stream.name, 0o600)
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            yield

    def entry(self, identity):
        if not isinstance(identity, str) or not ID.fullmatch(identity):
            raise ValueError('Invalid knowledge release identity')
        path = self.root / 'entries' / identity
        if path.is_symlink(): raise ValueError('Redirected release entry is not allowed')
        return path

    @staticmethod
    def config_token(path):
        from dotenv import dotenv_values
        from ..client import validate_token
        path=Path(path)
        if not path.is_absolute() or path.is_symlink() or not path.is_file() or path.stat().st_mode&0o077 or path.stat().st_size>65536:
            raise ValueError('Gateway authentication must use a bounded owner-only regular configuration')
        return validate_token(dict(dotenv_values(path)).get('KNOWLEDGE_API_TOKEN'))

    def bind_auth(self,path):
        path=Path(path).resolve();token=self.config_token(path)
        value={'config_file':str(path),'token_sha256':hashlib.sha256(token.encode()).hexdigest()}
        with self.lock():
            target=self.root/'gateway.json'
            if target.exists():
                if read_json(target)!=value:raise ValueError('Gateway authentication binding differs; credential migration is separate')
            else:private_json(target,value)

    def verify_gateway_token(self,token):
        binding=read_json(self.root/'gateway.json')
        if not hmac.compare_digest(binding['token_sha256'],hashlib.sha256(token.encode()).hexdigest()):
            raise ValueError('Gateway authentication differs from its immutable binding')

    def gateway_token(self):
        binding=read_json(self.root/'gateway.json');token=self.config_token(binding['config_file'])
        self.verify_gateway_token(token)
        return token

    def stage(self, bundle, worker):
        bundle.verify()
        with self.lock():
            path = self.entry(bundle.release_id)
            if path.exists(): raise FileExistsError('Release is already registered; it is not overwritten')
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            pending=Path(tempfile.mkdtemp(prefix='stage.pending-',dir=path.parent))
            private_json(pending / 'manifest.json', bundle.model_dump())
            private_json(pending / 'runtime.json', worker.model_dump())
            directory=os.open(pending,os.O_RDONLY)
            try:os.fsync(directory)
            finally:os.close(directory)
            os.rename(pending,path)
            directory=os.open(path.parent,os.O_RDONLY)
            try:os.fsync(directory)
            finally:os.close(directory)
        return bundle.release_id

    def load(self, identity):
        try:
            bundle=Bundle.verified(read_json(self.entry(identity) / 'manifest.json'))
            if bundle.release_id!=identity:raise ValueError('Release manifest is stored under a different identity')
            return bundle
        except FileNotFoundError as error:
            raise ValueError('Knowledge release is not registered') from error

    def worker(self, identity):
        self.load(identity)
        return Worker.model_validate(read_json(self.entry(identity) / 'runtime.json'))

    def state(self):
        path = self.root / 'state.json'
        if not path.exists(): return {'generation': 0, 'active': None, 'history': []}
        state = read_json(path)
        if (set(state) != {'generation', 'active', 'history'} or type(state['generation']) is not int or
                state['generation'] < 0 or not isinstance(state['history'], list)):
            raise ValueError('Release publication state is invalid')
        if state['active'] is not None: self.entry(state['active'])
        return state

    @staticmethod
    def published(state):
        ids = {item['to'] for item in state['history']}
        if state['active']: ids.add(state['active'])
        return ids

    def active(self):
        state = self.state()
        if state['active'] is None: raise ValueError('No production knowledge release is active')
        return self.load(state['active'])

    def public(self, identity):
        if identity not in self.published(self.state()):
            raise ValueError('Knowledge release is not a published retained version')
        return self.load(identity)

    def for_pins(self, pins):
        state = self.state()
        ids = self.published(state)
        # v1 has no complete identity: retain its first published pins binding.
        # Explicit v2 consumers can choose later reader revisions with the same pins.
        ordered=list(dict.fromkeys(item['to'] for item in state['history']))
        for identity in ordered:
            bundle = self.load(identity)
            if bundle.pins.model_dump() == pins.model_dump(): return bundle
        raise ValueError('No published knowledge release matches the requested pins')

    def activate(self, identity, *, expected_generation, probe, rollback=False):
        with self.lock():
            state = self.state()
            if expected_generation != state['generation']:
                raise ValueError('Release generation changed; repeat preflight')
            if rollback and identity not in self.published(state):
                raise ValueError('Rollback requires a previously published release')
            bundle, worker = self.load(identity), self.worker(identity)
            if state['active']:
                previous = self.load(state['active'])
                if (bundle.pins.quality_release != previous.pins.quality_release or
                        bundle.components.raw_baseline != previous.components.raw_baseline or
                        bundle.components.quality_manifest != previous.components.quality_manifest or
                        bundle.components.corpus_manifest != previous.components.corpus_manifest or
                        bundle.pins.corpus_version != previous.pins.corpus_version or
                        bundle.papers != previous.papers or bundle.records != previous.records):
                    raise ValueError('Scientific baseline changed; use a separately validated data migration')
            proof = probe(bundle, worker)
            if not isinstance(proof, dict) or proof.get('passed') is not True or proof.get('pins') != bundle.pins.model_dump():
                raise ValueError('Worker validation failed; production release is unchanged')
            updated = {'generation': state['generation'] + 1, 'active': identity,
                'history': state['history'] + [{'from': state['active'], 'to': identity,
                    'action': 'rollback' if rollback else 'activate',
                    'at': datetime.now(timezone.utc).isoformat()}]}
            archive = self.root / 'history' / ('state-' + str(state['generation']) + '-' + secrets.token_hex(5) + '.json')
            private_json(archive, state)
            pending = self.root / ('state.pending-' + secrets.token_hex(8))
            private_json(pending, updated)
            os.replace(pending, self.root / 'state.json')
            directory = os.open(self.root, os.O_RDONLY)
            try: os.fsync(directory)
            finally: os.close(directory)
        return updated
