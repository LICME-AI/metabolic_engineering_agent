"""Build identity must describe loaded code rather than subsequent disk edits."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "metabolic-agent/backend"))


class IdentityTests(unittest.TestCase):
    def test_configured_revision_and_source_digest_are_explicit(self):
        from app.release import capture_build
        folder = ROOT / "outputs/test-release"
        folder.mkdir(parents=True, exist_ok=True)
        fixture = Path(tempfile.mkdtemp(dir=folder))
        source = fixture / "metabolic-agent/backend/app"
        source.mkdir(parents=True)
        file = source / "example.py"
        file.write_text("VALUE = 1\n")
        with patch.dict("os.environ", {"APP_BUILD_REVISION": "a" * 40}):
            first = capture_build(fixture)
            file.write_text("VALUE = 2\n")
            second = capture_build(fixture)
        self.assertEqual(first["revision"], "a" * 40)
        self.assertEqual(len(first["source_sha256"]), 64)
        self.assertNotEqual(first["source_sha256"], second["source_sha256"])
        self.assertIsNone(first["dirty"])

    def test_health_keeps_startup_identity_when_files_change(self):
        from app import main, release
        with patch.object(release, "capture_build", side_effect=AssertionError("Must not recapture per request")):
            first = main.health()["build"]
            second = main.health()["build"]
        self.assertEqual(first, second)
        self.assertIn("revision", first)
        self.assertIn("source_sha256", first)
        self.assertNotIn("SECRET", json.dumps(first))


if __name__ == "__main__":
    unittest.main()
