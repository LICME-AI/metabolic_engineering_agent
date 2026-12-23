"""Run offline contracts with isolated data and a deliberately unreachable test database."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
import unittest

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/tests/unit.json")
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="unit-", dir=args.output.parent))
    for name in list(os.environ):
        if name.endswith("_API_KEY") or name in {"SECRET_KEY", "DATABASE_URL", "APP_BUILD_REVISION"}:
            os.environ.pop(name)
    os.environ.update(DATA_DIR=str(folder.resolve()),
        DATABASE_URL="postgresql+psycopg://unit_fixture@127.0.0.1:1/never_connect",
        SECRET_KEY="unit-tests-have-no-production-secret-key", LLM_MOCK="true",
        NEO4J_ENABLED="false", CORPUS_ENABLED="false", NEO4J_SEMANTIC_ENABLED="false", KB_VECTOR_ENABLED="false", KNOWLEDGE_API_URL="", KNOWLEDGE_API_TOKEN="",
        KNOWLEDGE_CORPUS_VERSION="", KNOWLEDGE_PROFILE_FINGERPRINT="", KNOWLEDGE_RELEASE_MODE="pinned",
        NEO4J_PINNED_RELEASE="false")
    sys.path.insert(0, str(ROOT / "metabolic-agent/backend"))
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    report = {"passed": result.wasSuccessful(), "tests": result.testsRun, "failures": len(result.failures),
              "errors": len(result.errors), "skipped": len(result.skipped),
              "python_environment": Path(sys.prefix).name, "python_version": sys.version.split()[0],
              "production_configuration_loaded": False, "database_connections_expected": False}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
