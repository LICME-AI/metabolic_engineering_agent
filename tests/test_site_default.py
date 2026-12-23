"""Offline HTTP and selection contracts. No provider or production DB calls."""
import secrets
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import site_default
from app.db import get_db
from app.models import LlmModel, Setting
from app.routers import models
from app.security import current_user


class SiteDefaultTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                               poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        LlmModel.__table__.create(engine)
        with engine.begin() as conn:
            # SQLite has JSON rather than the production JSONB type.
            conn.exec_driver_sql("CREATE TABLE settings (key TEXT PRIMARY KEY, value JSON, updated_at DATETIME)")
        self.db = Session(engine, expire_on_commit=False)
        self.addCleanup(self.db.close)
        self.user = SimpleNamespace(id="member", is_admin=True)
        self.cfg = {"model": {"default": "base-chat", "verify": "base-verify"},
                    "features": {"own_key": True}}
        self.base = dict(base_url="https://base.example/v1", api_format="anthropic",
                         api_key=secrets.token_hex(16))
        self.provider = dict(base_url="https://alternate.example/v1", api_format="openai",
                             api_key=secrets.token_hex(16))
        self.enterContext(patch.object(models, "get_cfg", return_value=self.cfg))
        self.enterContext(patch.object(models, "get_provider", side_effect=lambda over=None: {
            **self.base, **(over or {})}))
        self.db.add_all([
            LlmModel(id="shared", label="Alternate", model="other-chat", max_tokens=2048, **self.provider),
            LlmModel(id="partial", label="Inherit", model="inherited", max_tokens=512),
            LlmModel(id="off", label="Disabled", model="disabled", enabled=False),
            LlmModel(id="my", owner_id="member", label="Private", model="private", **self.provider),
            LlmModel(id="theirs", owner_id="other", label="Not mine", model="inaccessible", **self.provider)])
        self.db.commit()
        app = FastAPI()
        app.include_router(models.router)
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[current_user] = lambda: self.user
        self.client = self.enterContext(TestClient(app))

    def choose(self, mid, status=200):
        response = self.client.put("/api/admin/default-model", json={"model_id": mid})
        self.assertEqual(response.status_code, status, response.text)
        self.assertNotIn(self.provider["api_key"], response.text)
        return response.json()

    def menu(self):
        response = self.client.get("/api/models")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def route(self, mid=None):
        return models.resolve(self.db, self.user, mid)

    def test_default_matches_explicit_complete_route_without_copying_secrets(self):
        before = self.menu()
        self.assertEqual(before["default"]["model"], "base-chat")
        self.assertIsNone(self.route()["upstream"])
        manual = self.route("shared")
        chosen = self.choose("shared")
        self.assertEqual(self.menu()["default"], chosen)
        self.assertEqual((chosen["id"], chosen["source_id"], chosen["model"]), ("", "shared", "other-chat"))
        self.assertNotIn("api_key", chosen)
        self.assertEqual(self.route(), manual)
        self.assertEqual(self.route()["upstream"], self.provider)
        self.assertEqual(self.route()["max_tokens"], 2048)
        self.assertFalse(self.route()["own"])
        self.assertEqual(self.db.execute(select(Setting.key, Setting.value)).all(),
                         [(site_default.SETTING_KEY, "shared")])
        for key in ("site", "mine", "site_base_url", "site_format"):
            self.assertEqual(self.menu()[key], before[key])

    def test_restore_switch_and_repeat(self):
        before = self.menu()
        self.choose("shared")
        self.choose("partial")
        self.choose("partial")
        self.assertEqual(self.route(), self.route("partial"))
        self.assertIsNone(self.route()["upstream"])
        self.assertEqual(self.route()["max_tokens"], 512)
        self.choose(None)
        self.assertEqual(self.menu(), before)
        self.assertEqual(self.route()["model"], "base-chat")

    def test_ordinary_users_cannot_choose_or_clear(self):
        self.choose("shared")
        self.user.is_admin = False
        self.choose("partial", 403)
        self.choose(None, 403)
        self.assertEqual(self.route()["upstream"], self.provider)
        self.assertEqual(self.menu()["default"]["source_id"], "shared")

    def test_private_missing_disabled_and_malformed_choices_preserve_default(self):
        self.choose("partial")
        for mid, status in (("my", 404), ("theirs", 404), ("missing", 404), ("off", 409),
                            ("", 422), ("x" * 33, 422)):
            self.choose(mid, status)
        self.assertEqual(self.client.put("/api/admin/default-model", json={}).status_code, 422)
        self.assertEqual(self.route()["model"], "inherited")

    def test_explicit_and_personal_choices_stay_independent(self):
        manual = self.route("partial")
        self.choose("shared")
        self.assertEqual(self.route("partial"), manual)
        with patch.object(models, "_destination", return_value=self.provider["base_url"]):
            self.assertTrue(self.route("my")["own"])
            self.assertEqual(self.route("my")["model"], "private")
        for mid in (None, "", "theirs", "off", "missing"):
            self.assertEqual(self.route(mid), self.route("shared"))
        self.cfg["features"]["own_key"] = False
        self.assertEqual(self.route("my"), self.route("shared"))

    def test_guard_disable_delete_and_live_edits(self):
        self.choose("shared")
        path = "/api/models/shared"
        self.assertEqual(self.client.delete(path).status_code, 409)
        self.assertEqual(self.client.patch(path, json={"enabled": False}).status_code, 409)
        body = {"model": "renamed", "max_tokens": 777}
        self.assertEqual(self.client.patch(path, json=body).status_code, 200)
        self.assertEqual(self.menu()["default"]["model"], "renamed")
        self.assertEqual(self.route()["max_tokens"], 777)
        self.choose(None)
        self.assertEqual(self.client.patch(path, json={"enabled": False}).status_code, 200)
        self.assertEqual(self.client.delete(path).status_code, 200)

    def test_bad_persisted_reference_never_exposes_private_routes(self):
        self.choose("shared")
        row = self.db.get(Setting, site_default.SETTING_KEY)
        for mid in ("off", "my", "theirs", "deleted", {"bad": True}):
            row.value = mid
            self.db.commit()
            self.assertIsNone(self.menu()["default"]["source_id"])
            self.assertEqual(self.route()["model"], "base-chat")
            self.assertIsNone(self.route()["upstream"])

    def test_long_name_cannot_break_run_or_usage_columns(self):
        self.choose("shared")
        long_name = "x" * (site_default.MAX_RECORDED_NAME + 1)
        self.db.get(LlmModel, "partial").model = long_name
        self.db.commit()
        self.choose("partial", 422)
        self.assertEqual(self.client.patch("/api/models/shared", json={"model": long_name}).status_code, 422)
        self.assertEqual(self.route()["model"], "other-chat")
