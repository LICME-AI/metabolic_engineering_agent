"""Check actual SPA responses without running startup tasks or accessing a database."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import main
from app.config import Settings


class IcpFooterTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.settings = SimpleNamespace(site_icp_number="")
        override = patch.object(main, "get_settings", return_value=self.settings)
        override.start()
        self.addCleanup(override.stop)

    def test_unconfigured_site_has_unchanged_entry(self):
        response = self.client.get("/")
        self.assertEqual(response.content, (main.DIST / "index.html").read_bytes())
        self.assertNotIn("beian.miit.gov.cn", response.text)

    def test_preserve_number_on_all_routes(self):
        for number in ("苏ICP备00000000号", "苏ICP备00000000号-12"):
            self.settings.site_icp_number = Settings(site_icp_number=number).site_icp_number
            for path in ("/", "/index.html", "/chat", "/kb", "/projects/demo", "/admin"):
                with self.subTest(path=path, number=number):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.headers["cache-control"], "no-cache")
                    self.assertEqual(response.text.count('<footer class="site-footer">'), 1)
                    self.assertIn('href="https://beian.miit.gov.cn/" target="_blank" '
                                  'rel="noopener noreferrer">' + number + "</a>", response.text)
                    self.assertIn('href="/assets/site-footer.css"', response.text)
                    self.assertLess(response.text.index('id="root"></div>'), response.text.index("<footer"))

    def test_assets_and_api_are_not_wrapped(self):
        self.settings.site_icp_number = "苏ICP备00000000号-12"
        css = self.client.get("/assets/site-footer.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("text/css", css.headers["content-type"])
        self.assertNotIn("<footer", css.text)
        for path in ("/api/not-a-page", "/gw/not-a-page", "/mcp/not-a-page"):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_invalid_setting_rejected(self):
        for number in ("<script>", "苏ICP备00000000号-1A", "website"):
            with self.assertRaises(ValidationError):
                Settings(site_icp_number=number)
