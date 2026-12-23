"""Configure a private Kimi Coding provider and site model; no model request is sent."""
import argparse
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sys
import traceback
from zoneinfo import ZoneInfo

import httpx

from server_setup import load_config, write_private

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/server.env')
    parser.add_argument('--base-url', default='https://api.kimi.com/coding/v1')
    parser.add_argument('--model', default='kimi-for-coding')
    args = parser.parse_args()
    values = load_config(args.config)
    if not values.get('LLM_API_KEY'):
        raise ValueError('Save LLM_API_KEY privately before configuring the real provider')
    response = httpx.get(values['PUBLIC_BASE_URL'].rstrip('/') + '/api/health', trust_env=False, timeout=5)
    response.raise_for_status()
    if response.json().get('active_runs') != 0:
        raise RuntimeError('Active runs must finish before changing the site provider')
    sys.path.insert(0, str(ROOT / 'metabolic-agent/backend'))
    from sqlalchemy import select
    from app.agent.endpoints import api_endpoint
    from app.db import SessionLocal
    from app.models import LlmModel, Setting
    from app.neo4j.operator_config import atomic_write, rewrite, unchanged
    from app.runtime import get_cfg
    api_endpoint(args.base_url, 'messages')
    raw = args.config.read_bytes()
    stamp = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S%f')
    backup_dir = ROOT / 'outputs/server/backups' / ('kimi-' + stamp)
    backup_dir.mkdir(parents=True, mode=0o700)
    write_private(backup_dir / 'server.env', raw.decode())
    cfg = get_cfg(fresh=True)
    patches = {
        'provider': {'base_url': args.base_url, 'api_format': 'anthropic'},
        'model': dict(cfg['model'], default=args.model, verify=args.model,
                      reasoning_effort='low', max_tokens=8192),
        'prices': {'input': 0.0, 'cache_read': 0.0, 'output': 0.0},
        'limits': dict(cfg['limits'], qa_seconds=max(300, cfg['limits']['qa_seconds'])),
    }
    with SessionLocal() as db:
        previous = {}
        for name in patches:
            row = db.get(Setting, name)
            previous[name] = deepcopy(row.value) if row is not None else None
        model = db.scalar(select(LlmModel).where(LlmModel.owner_id.is_(None), LlmModel.model == args.model))
        previous['site_model'] = ({key: getattr(model, key) for key in
            ['id', 'label', 'model', 'base_url', 'api_format', 'api_key', 'max_tokens', 'enabled']}
            if model is not None else None)
        write_private(backup_dir / 'settings.json', json.dumps(previous, ensure_ascii=False, indent=2))
        for name, value in patches.items():
            row = db.get(Setting, name)
            if row is None:
                db.add(Setting(key=name, value=value))
            else:
                row.value = value
        if model is None:
            model = LlmModel(owner_id=None, label='Kimi Coding Plan', model=args.model)
            db.add(model)
        model.label, model.base_url, model.api_format = 'Kimi Coding Plan', args.base_url, 'anthropic'
        model.api_key, model.max_tokens, model.enabled = '', 8192, True
        unchanged(args.config, raw)
        atomic_write(args.config, rewrite(raw, {'LLM_BASE_URL': args.base_url, 'LLM_API_FORMAT': 'anthropic',
            'LLM_MOCK': 'false', 'MODEL_DEFAULT': args.model, 'MODEL_VERIFY': args.model,
            'LLM_MAX_TOKENS': '8192', 'QA_MAX_SECONDS': '300'}))
        try:
            db.commit()
        except Exception:
            atomic_write(args.config, raw)
            print(traceback.format_exc().replace(values['LLM_API_KEY'], '[redacted]'), file=sys.stderr)
            raise RuntimeError('Settings transaction failed; private configuration restored') from None
        result = {'provider': 'Kimi Coding Plan', 'base_url': args.base_url, 'api_format': 'anthropic',
                  'model': args.model, 'model_id': model.id, 'mock': False,
                  'billing': 'subscription_quota_rmb_estimate_disabled', 'backup': str(backup_dir)}
    (backup_dir / 'receipt.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
