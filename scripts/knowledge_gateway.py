"""Start a stable loopback gateway; this process has no publication API."""
import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'metabolic-agent/backend'))


def main():
    from release_tools.artifacts import private_config
    from app.knowledge.releases.store import Registry
    from app.knowledge.releases.gateway import create_gateway
    import uvicorn
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registry',type=Path,required=True)
    parser.add_argument('--auth-config',type=Path,required=True)
    parser.add_argument('--port',type=int,required=True)
    args=parser.parse_args()
    if not 1024<=args.port<=65535:raise ValueError('Gateway requires an unprivileged loopback port')
    config=private_config(args.auth_config)
    registry=Registry(args.registry,create=False)
    registry.verify_gateway_token(config['KNOWLEDGE_API_TOKEN'])
    app=create_gateway(registry,config['KNOWLEDGE_API_TOKEN'])
    uvicorn.run(app,host='127.0.0.1',port=args.port,access_log=False,log_level='warning')


if __name__=='__main__':
    from app.knowledge.releases.diagnostics import safe_traceback
    try:main()
    except Exception as error:
        print(safe_traceback(error),file=sys.stderr)
        raise SystemExit(1)
