"""Entry point for a private, immutable published graph snapshot."""
from release_tools.pinned_reader import main


if __name__=='__main__':
    import sys
    import traceback
    from pathlib import Path
    try:main()
    except Exception as error:
        for frame in traceback.extract_tb(error.__traceback__):
            print(f'{Path(frame.filename).name}:{frame.lineno} in {frame.name}',file=sys.stderr)
        print(type(error).__name__+': pinned release query failed',file=sys.stderr)
        raise SystemExit(1)
