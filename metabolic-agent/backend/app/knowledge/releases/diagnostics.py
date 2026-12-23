"""Useful exception locations without serializing credentials or endpoint values."""
from pathlib import Path
import traceback


def safe_traceback(error):
    frames = traceback.extract_tb(error.__traceback__)
    lines = ['Traceback (sanitized locations):']
    lines.extend(f'  {Path(frame.filename).name}:{frame.lineno} in {frame.name}' for frame in frames)
    lines.append(type(error).__name__ + ': controlled knowledge operation failed')
    return '\n'.join(lines)
