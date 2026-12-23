"""Read regular result files without following workspace links."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import stat
import traceback

log = logging.getLogger(__name__)


def _linked(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _relative_file(workspace: Path, candidate: Path) -> Path | None:
    root = workspace.absolute()
    absolute = Path(os.path.abspath(candidate))
    if _linked(root) or not absolute.is_relative_to(root):
        return None
    relative = absolute.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        if _linked(current) or not current.resolve().is_relative_to(root.resolve()):
            return None
    return relative if relative.parts else None


def read_result(workspace: Path, candidate: Path, limit: int, *, newer_than: float | None = None) -> bytes | None:
    """Return bounded bytes; linked, stale, oversized or non-regular files are skipped."""
    try:
        relative = _relative_file(workspace, candidate)
        if relative is None:
            return None
        if os.name == "posix":
            # Open each directory relative to its pinned parent descriptor. Replacing
            # a checked directory with a symlink cannot redirect the subsequent read.
            directory = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                for part in relative.parts[:-1]:
                    next_directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                    os.close(directory)
                    directory = next_directory
                descriptor = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            finally:
                os.close(directory)
        else:
            descriptor = os.open(workspace / relative, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        with os.fdopen(descriptor, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_size > limit
                    or (newer_than is not None and metadata.st_mtime < newer_than)):
                return None
            data = stream.read(limit + 1)
            return data if len(data) <= limit else None
    except (OSError, ValueError, RuntimeError):
        log.warning("Result file could not be collected:\n%s", traceback.format_exc())
        return None
