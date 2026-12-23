"""Store an API key privately using a hidden terminal prompt, never command arguments."""
import argparse
import getpass
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
from app.neo4j.operator_config import atomic_write, backup, rewrite, unchanged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/server.env')
    args = parser.parse_args()
    if args.config.stat().st_mode & 0o077:
        raise PermissionError('Configuration must be private (0600)')
    raw = args.config.read_bytes()
    key = getpass.getpass('API key (hidden): ').strip()
    if len(key) < 16 or any(c.isspace() for c in key):
        raise ValueError('API key is empty, too short, or contains whitespace')
    folder = ROOT / 'outputs/server/backups'
    folder.mkdir(parents=True, exist_ok=True)
    backup(folder, raw)
    unchanged(args.config, raw)
    atomic_write(args.config, rewrite(raw, {'LLM_API_KEY': key}))
    print('Saved API key to private configuration (0600); key was not printed')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
