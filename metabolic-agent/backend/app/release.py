"""Capture code identity once when this server process imports the application."""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import os
from pathlib import Path
import re
import subprocess
import traceback

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]


def source_digest(root: Path) -> str:
    files = set((root / "metabolic-agent/backend/app").rglob("*.py"))
    files.update(path for path in (root / "metabolic-agent/frontend/dist").rglob("*") if path.is_file())
    files.update(path for path in (root / "scripts").rglob("*") if path.suffix in {".py", ".sh"})
    files.update(root.glob("requirements*.txt"))
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def capture_build(root: Path = ROOT) -> dict:
    revision = os.environ.get("APP_BUILD_REVISION", "").strip()
    if revision and not re.fullmatch(r"[0-9a-fA-F]{7,64}", revision):
        raise ValueError("APP_BUILD_REVISION must be a Git revision hash")
    dirty = None
    try:
        def git(*arguments):
            return subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True,
                                  text=True, timeout=3).stdout.strip()
        if Path(git("rev-parse", "--show-toplevel")).resolve() == root.resolve():
            revision = revision or git("rev-parse", "HEAD")
            dirty = bool(git("status", "--porcelain", "--untracked-files=normal"))
    except (OSError, subprocess.SubprocessError):
        log.debug("Git metadata is unavailable for this source archive:\n%s", traceback.format_exc())
    return {"revision": revision or "unknown", "dirty": dirty, "source_sha256": source_digest(root),
            "started_at": dt.datetime.now(dt.timezone.utc).isoformat()}


STARTED_BUILD = capture_build()
