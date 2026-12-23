"""Only operators choose network destinations for member-owned model keys."""
from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit, urlunsplit

from .endpoints import api_endpoint


def canonical_base_url(base_url: str) -> str:
    endpoint = urlsplit(api_endpoint(base_url, "models"))
    # Accessing port validates malformed ports before any network request.
    port = endpoint.port
    host = (endpoint.hostname or "").lower()
    if ":" in host:
        host = "[" + host + "]"
    if port is not None and (endpoint.scheme, port) not in {("https", 443), ("http", 80)}:
        host += ":" + str(port)
    return urlunsplit((endpoint.scheme, host, endpoint.path[:-len("/models")], "", ""))


def member_base_url(base_url: str, approved: Iterable[str]) -> str:
    canonical = canonical_base_url(base_url)
    if canonical not in {canonical_base_url(item) for item in approved if item}:
        raise PermissionError("成员只能使用管理员已配置并启用的模型服务地址")
    return canonical


def validate_member_destination(base_url: str, db=None) -> str:
    from sqlalchemy import select

    from ..db import SessionLocal
    from ..models import LlmModel
    from ..runtime import get_cfg, get_provider

    if not get_cfg()["features"]["own_key"]:
        raise PermissionError("管理员没有开放成员使用自己的密钥")
    if db is None:
        with SessionLocal() as session:
            return validate_member_destination(base_url, session)
    approved = [get_provider()["base_url"]]
    approved.extend(db.scalars(select(LlmModel.base_url).where(LlmModel.owner_id.is_(None), LlmModel.enabled.is_(True))))
    return member_base_url(base_url, approved)
