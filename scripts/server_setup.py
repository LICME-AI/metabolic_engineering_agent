"""Local configuration and administrator provisioning for the Linux server."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from dotenv import dotenv_values


def write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(content)


def prepare_config(root: Path, config: Path) -> None:
    if config.exists():
        raise FileExistsError(f"Configuration already exists; edit it explicitly: {config}")
    template = root / "configs" / "server.env.example"
    values = dict(dotenv_values(template))
    data = root / "metabolic-agent" / "data"
    values.update(
        SECRET_KEY=secrets.token_urlsafe(48),
        DATA_DIR=str(data),
        KB_PACKAGE_DIR=str(data / "kb" / "data-examples-handoff-20261113" / "knowledge_sample"),
    )
    write_private(config, "".join(f"{key}={json.dumps(value or '', ensure_ascii=False)}\n" for key, value in values.items()))


def load_config(config: Path) -> dict[str, str]:
    if not config.is_file():
        raise FileNotFoundError(f"Run --prepare first: {config}")
    if config.stat().st_mode & 0o077:
        raise PermissionError(f"Configuration must only be accessible by its owner: {config}")
    values = {key: value or "" for key, value in dotenv_values(config).items()}
    if len(values.get("SECRET_KEY", "")) < 32:
        raise ValueError("SECRET_KEY must contain at least 32 characters")
    for key, value in values.items():
        os.environ[key] = value
    for name in ("NO_PROXY", "no_proxy"):
        existing = os.environ.get(name, "")
        os.environ[name] = ",".join(filter(None, (existing, "127.0.0.1", "localhost")))
    return values


def bootstrap_admin(data: Path) -> Path:
    # Imports intentionally happen after configuration is loaded: app.db starts PostgreSQL.
    from sqlalchemy import select

    from app.db import SessionLocal, init_db
    from app.models import User
    from app.routers.auth import add_example_project
    from app.security import hash_password

    init_db()
    credentials = data / "server" / "admin-credentials.json"
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == "admin"))
        if user is not None:
            if not user.is_admin or user.disabled:
                raise RuntimeError("Existing admin account is disabled or lacks administrator access")
            return credentials
        if credentials.exists():
            account = json.loads(credentials.read_text(encoding="utf-8"))
        else:
            account = {"username": "admin", "password": secrets.token_urlsafe(24)}
            write_private(credentials, json.dumps(account, ensure_ascii=False, indent=2) + "\n")
        if account.get("username") != "admin" or len(account.get("password", "")) < 16:
            raise ValueError("Invalid bootstrap credentials file")
        user = User(username="admin", password_hash=hash_password(account["password"]), is_admin=True,
                    display_name="管理员", daily_token_limit=None)
        db.add(user)
        db.flush()
        add_example_project(db, user)
        db.commit()
    return credentials
