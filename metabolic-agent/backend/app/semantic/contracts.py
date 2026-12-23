"""Small shared contracts; safe to import in either worker environment."""
import hashlib
import json
import math
from pathlib import Path


class SemanticError(RuntimeError):
    """Retrieval cannot establish the configured model or evidence identity."""


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def file_hash(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def vector_valid(vector, dimension):
    if (not isinstance(vector, list) or len(vector) != dimension or
            any(isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x) for x in vector)):
        raise SemanticError('问题向量维度、类型或有限性校验失败。')
    norm = math.sqrt(sum(x * x for x in vector))
    if abs(norm - 1) > 0.01:
        raise SemanticError('问题向量未按原协议进行 L2 归一化。')


def profile_fingerprint(profile):
    return digest({key: value for key, value in profile.items() if key not in {'created_at', 'compatibility_receipt'}})


def chunk_hash(chunk):
    return digest({key: value for key, value in chunk.items()
                   if key not in {'chunk_hash', 'embedding', 'embedding_run_id', 'embedding_device'}})
