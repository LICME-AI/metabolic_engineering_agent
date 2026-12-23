"""登录鉴权:bcrypt 存密码,JWT 放在 Authorization 头或 httpOnly cookie。"""
from __future__ import annotations

import datetime as dt

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import User

COOKIE = "ma_token"


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode("utf-8")[:72], bcrypt.gensalt()).decode()


def check_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode("utf-8")[:72], hashed.encode())
    except ValueError:
        return False


def make_token(user: User) -> str:
    s = get_settings()
    exp = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=s.token_hours)
    return jwt.encode({"sub": user.id, "exp": exp}, s.secret_key, algorithm="HS256")


def _token_from(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get(COOKIE) or request.query_params.get("access_token")


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    tok = _token_from(request)
    if not tok:
        raise HTTPException(401, "请先登录")
    try:
        payload = jwt.decode(tok, get_settings().secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "登录已过期,请重新登录")
    user = db.get(User, payload.get("sub"))
    if not user or user.disabled:
        raise HTTPException(401, "账号不可用")
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "需要管理员权限")
    return user
