"""Check and switch this app to the latest formally published Neo4j release."""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys
import traceback


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / 'metabolic-agent/backend'))
    from app.neo4j.operator_update import switch

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=root / 'configs/server.env')
    parser.add_argument('--check', action='store_true', help='Validate published versions without modifying config or restarting')
    parser.add_argument('--probe-query', default='glucose', help='Known entity used for the bounded read-only preflight')
    args = parser.parse_args()
    result = switch(args.config, root, check_only=args.check, probe_query=args.probe_query)
    messages = {'checked': '正式发布与读取检查通过；未修改配置或重启应用。',
                'up_to_date': '连接配置已是最新正式版，无需切换。',
                'updated': '本应用已切换并重新加载正式版连接。',
                'reloaded': '配置已是最新正式版，已重新加载应用连接。',
                'configured_service_stopped': '连接配置已更新；应用原本未运行，下次启动时生效。'}
    print(messages[result['status']])
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s %(message)s')
    try:
        main()
    except Exception:
        logging.getLogger(__name__).error('Operator update failed:\n%s', traceback.format_exc())
        raise SystemExit(1)
