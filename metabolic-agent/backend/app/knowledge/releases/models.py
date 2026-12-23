"""Public release identity is separate from private worker routing/configuration."""
from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..contracts import API_VERSION, Pins, sha256

ID = re.compile(r'kbr_[a-f0-9]{64}\Z')


class Frozen(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)


class FrozenPins(Pins):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)


class Components(Frozen):
    raw_baseline: str = Field(pattern=r'^[a-f0-9]{64}$')
    quality_manifest: str = Field(pattern=r'^[a-f0-9]{64}$')
    entity_manifest: str = Field(pattern=r'^[a-f0-9]{64}$')
    corpus_manifest: str = Field(pattern=r'^[a-f0-9]{64}$')
    pointer: str = Field(pattern=r'^[a-f0-9]{64}$')
    reader_code: str = Field(pattern=r'^[a-f0-9]{64}$')
    browse_manifest: str = Field(pattern=r'^[a-f0-9]{64}$')


class Bundle(Frozen):
    manifest_version: Literal[1] = 1
    api_version: Literal['metabolic_knowledge_v1'] = API_VERSION
    release_id: str = Field(pattern=r'^kbr_[a-f0-9]{64}$')
    source_release: str = Field(pattern=r'^[A-Za-z0-9_.-]{1,200}$')
    pins: FrozenPins
    papers: int = Field(ge=0)
    records: int = Field(ge=0)
    components: Components

    @classmethod
    def seal(cls, **values):
        values = dict(values)
        if isinstance(values.get('pins'), Pins): values['pins'] = values['pins'].model_dump()
        draft = cls.model_validate({'release_id': 'kbr_' + '0' * 64, **values})
        identity = sha256(draft.model_dump(exclude={'release_id'}))
        return draft.model_copy(update={'release_id': 'kbr_' + identity})

    def verify(self):
        if self.release_id != 'kbr_' + sha256(self.model_dump(exclude={'release_id'})):
            raise ValueError('Knowledge bundle identity does not match its contents')
        return self

    @classmethod
    def verified(cls, data):
        return cls.model_validate(data).verify()


def loopback_root(value):
    if not isinstance(value, str) or any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise ValueError('Worker endpoint contains invalid characters')
    try:
        url = urlsplit(value)
        if (url.scheme != 'http' or url.username is not None or url.password is not None or
                '?' in value or '#' in value or url.path not in {'', '/'} or not url.hostname):
            raise ValueError('Worker endpoint must be an HTTP root')
        address = ipaddress.ip_address(url.hostname)
        port = url.port
        if not address.is_loopback or getattr(address, 'scope_id', None) is not None or port is None or not 1 <= port <= 65535:
            raise ValueError('Worker endpoint must have an unscoped loopback address and nonzero port')
    except ValueError as error:
        raise ValueError('Invalid loopback worker endpoint') from error
    host = f'[{address}]' if address.version == 6 else str(address)
    return urlunsplit(('http', host + ':' + str(port), '', '', ''))


class Worker(Frozen):
    url: str
    config_file: str

    @field_validator('url')
    @classmethod
    def endpoint(cls, value):
        return loopback_root(value)

    @field_validator('config_file')
    @classmethod
    def absolute_configuration(cls, value):
        if not Path(value).is_absolute() or any(ord(c) < 32 for c in value):
            raise ValueError('Worker configuration must be an absolute controlled file path')
        return value
