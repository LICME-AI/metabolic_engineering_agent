"""Start the imported application with explicit Linux configuration."""
from __future__ import annotations

import argparse
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import traceback

from server_setup import bootstrap_admin, load_config, prepare_config


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=root / "configs" / "server.env")
    parser.add_argument("--prepare", action="store_true", help="Generate a private configuration without starting services")
    args = parser.parse_args()
    if args.prepare:
        prepare_config(root, args.config)
        print(f"Prepared private configuration: {args.config}")
        return
    values = load_config(args.config)
    logs = root / "outputs" / "server"
    logs.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(logs / "server.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler, logging.StreamHandler()],
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    sys.path.insert(0, str(root / "metabolic-agent" / "backend"))
    credentials = bootstrap_admin(Path(values["DATA_DIR"]))
    logging.getLogger(__name__).info("Administrator credential file: %s", credentials)
    import uvicorn

    uvicorn.run("app.main:app", host=values["HOST"], port=int(values["PORT"]),
                workers=1, log_config=None, access_log=False)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logging.getLogger(__name__).error("Server startup failed:\n%s", traceback.format_exc())
        raise SystemExit(1)
