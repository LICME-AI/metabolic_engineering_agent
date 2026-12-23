from __future__ import annotations

import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Project, User
from ..runtime import effective_limit, get_cfg
from ..security import COOKIE, check_password, current_user, hash_password, make_token

router = APIRouter(prefix="/api/auth", tags=["auth"])


def user_dict(u: User) -> dict:
    limit = effective_limit(u.daily_token_limit)
    return {"id": u.id, "username": u.username, "display_name": u.display_name or u.username, "is_admin": u.is_admin,
            "daily_token_limit": u.daily_token_limit, "effective_limit": limit, "no_quota": limit <= 0, "prefs": u.prefs or {}}


EXAMPLE_NAME = "示例项目 · 酵母脂肪酸衍生物"
EXAMPLE_DESC = "用知识库里的样例文献,了解酿酒酵母生产脂肪酸衍生物的改造策略。可以直接在这里提问,或上传自己的材料。"


def add_example_project(db: Session, user: User) -> None:
    """每个新账号都带一个示例项目(预置账号、管理员新建的、自己注册的都一样),进来就有地方可以试。"""
    db.add(Project(user_id=user.id, name=EXAMPLE_NAME, is_example=True, description=EXAMPLE_DESC))


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


# 防暴力猜密码:同一个账号 10 分钟内连续输错 8 次,就先锁 10 分钟(只在内存里记,重启清零)
FAIL_WINDOW, FAIL_MAX = 600, 8
_fails: dict[str, list[float]] = {}
_fails_lock = threading.Lock()


def _recent_fails(key: str) -> int:
    cutoff = time.time() - FAIL_WINDOW
    with _fails_lock:
        kept = [t for t in _fails.get(key, []) if t > cutoff]
        if kept:
            _fails[key] = kept
        else:
            _fails.pop(key, None)
        return len(kept)


@router.post("/login")
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)):
    key = body.username.strip().lower()
    if _recent_fails(key) >= FAIL_MAX:
        raise HTTPException(429, "密码连续输错次数太多,请 10 分钟后再试")
    u = db.scalar(select(User).where(User.username == body.username.strip()))
    if u is None or u.disabled or not check_password(body.password, u.password_hash):
        with _fails_lock:
            if len(_fails) < 5000:       # 防止被大量不存在的账号名撑大
                _fails.setdefault(key, []).append(time.time())
        raise HTTPException(401, "账号或密码不对")
    with _fails_lock:
        _fails.pop(key, None)
    token = make_token(u)
    s = get_settings()
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=s.cookie_secure, max_age=s.token_hours * 3600, path="/")
    return {"token": token, "user": user_dict(u)}


# ---------- 自助注册 ----------
# 注册出来的账号额度是 0:能登录、能看知识库,但要等管理员分配额度(或者自己填密钥)才能提问。
REG_WINDOW, REG_MAX = 3600, 30         # 同一个来源一小时最多注册 30 个(课题组的人常在同一个出口地址后面),防止被脚本刷
_regs: dict[str, list[float]] = {}


class RegisterIn(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=64)


@router.get("/options")
def options():
    """登录页要知道的事:现在让不让自己注册。不需要登录就能读,所以只给这一项。"""
    return {"register": bool(get_cfg()["features"]["register"])}


@router.post("/register")
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    if not get_cfg()["features"]["register"]:
        raise HTTPException(403, "现在没有开放注册,请联系管理员开账号")
    ip = request.client.host if request.client else "?"
    cutoff = time.time() - REG_WINDOW
    with _fails_lock:
        recent = [t for t in _regs.get(ip, []) if t > cutoff]
        if len(recent) >= REG_MAX:
            raise HTTPException(429, "注册得太频繁了,过一会儿再试")
        if len(_regs) < 5000:
            _regs[ip] = recent + [time.time()]
    name = body.username.strip()
    if db.scalar(select(User).where(User.username == name)) is not None:
        raise HTTPException(409, "这个账号名已经有人用了,换一个")
    u = User(username=name, password_hash=hash_password(body.password), display_name=body.display_name.strip(), daily_token_limit=0)
    db.add(u)
    db.flush()
    add_example_project(db, u)
    db.commit()
    token = make_token(u)
    s = get_settings()
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", secure=s.cookie_secure, max_age=s.token_hours * 3600, path="/")
    return {"token": token, "user": user_dict(u)}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(u: User = Depends(current_user)):
    return user_dict(u)


class PasswordIn(BaseModel):
    old: str
    new: str = Field(min_length=6, max_length=128)


@router.post("/password")
def change_password(body: PasswordIn, u: User = Depends(current_user), db: Session = Depends(get_db)):
    if not check_password(body.old, u.password_hash):
        raise HTTPException(400, "原密码不对")
    u.password_hash = hash_password(body.new)
    db.merge(u)
    db.commit()
    return {"ok": True}
