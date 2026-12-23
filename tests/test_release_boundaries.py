"""Regression tests for exported bytes, member model destinations and cancellation."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "metabolic-agent/backend"))
from app.agent import manager, sandbox
from app.routers import models


class OutputBoundaryTests(unittest.TestCase):
    def setUp(self):
        parent = ROOT / "outputs/test-release"
        parent.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(dir=parent))
        self.workspace = self.folder / "workspace"
        self.workspace.mkdir()
        self.outside = self.folder / "outside.txt"
        self.outside.write_bytes(b"outside-test-marker")
        self.context = SimpleNamespace(workspace=str(self.workspace), user_id="test-user",
            project_id=None, conversation_id="test-conversation", run_id="test-run")

    def collect(self, presented=(), start=None):
        captured = []
        def store(db, **data):
            captured.append(data["data"])
            return SimpleNamespace(id="result", name=data["name"], size=len(data["data"]), mime="text/plain")
        with patch.object(manager, "store_bytes", side_effect=store), \
                patch.object(manager, "get_settings", return_value=SimpleNamespace(upload_max_mb=1)):
            manager._collect_outputs(None, self.context, start or time.time() - 10, list(presented))
        return captured

    @unittest.skipIf(os.name == "nt", "Linux symlink regression")
    def test_output_directory_link_cannot_export_outside_bytes(self):
        (self.workspace / "outputs").symlink_to(self.folder, target_is_directory=True)
        self.assertEqual(self.collect(), [])

    @unittest.skipIf(os.name == "nt", "Linux symlink regression")
    def test_output_file_link_cannot_export_outside_bytes(self):
        output = self.workspace / "outputs"
        output.mkdir()
        (output / "leak.txt").symlink_to(self.outside)
        self.assertEqual(self.collect(), [])

    def test_normal_nested_output_is_exported_once(self):
        output = self.workspace / "outputs/nested"
        output.mkdir(parents=True)
        file = output / "answer.txt"
        file.write_bytes(b"valid-test-answer")
        self.assertEqual(self.collect([str(file)]), [b"valid-test-answer"])

    def test_presented_parent_path_and_large_files_are_rejected(self):
        (self.workspace / "large.txt").write_bytes(b"x" * (1024 * 1024 + 1))
        self.assertEqual(self.collect(["../outside.txt", "large.txt"]), [])

    def test_old_automatic_outputs_are_not_exported(self):
        output = self.workspace / "outputs"
        output.mkdir()
        file = output / "old.txt"
        file.write_bytes(b"old")
        os.utime(file, (1, 1))
        self.assertEqual(self.collect(), [])


class MemberDestinationTests(unittest.IsolatedAsyncioTestCase):
    def test_site_model_omitted_url_keeps_default_provider_inheritance(self):
        user = SimpleNamespace(is_admin=True, id="operator")
        db = MagicMock()
        provider = {"base_url": "https://old.example/v1", "api_key": "old-fixture", "api_format": "anthropic"}
        with patch.object(models, "get_provider", return_value=provider), \
                patch.object(models, "model_dict", side_effect=lambda value: {"base_url": value.base_url}):
            result = models.create_model(models.ModelIn(site=True, label="inherit", model="fixture"), user, db)
        self.assertEqual(result["base_url"], "", "An omitted site URL must keep following the default provider")
        record = db.add.call_args.args[0]
        record.id = "site-model"
        db.get.return_value = record
        new_provider = dict(provider, base_url="https://new.example/v1", api_key="new-fixture")
        with patch.object(models, "get_provider", return_value=new_provider), \
                patch.object(models, "get_cfg", return_value={"model": {"default": "fixture"}}):
            resolved = models.resolve(db, user, record.id)
        self.assertIsNone(resolved["upstream"], "The site default URL and key must be resolved together")

    def test_create_patch_resolve_and_test_reject_old_or_new_unapproved_urls(self):
        from app import runtime
        user = SimpleNamespace(is_admin=False, id="member")
        db = MagicMock()
        db.scalars.return_value = []
        db.scalar.return_value = None
        record = SimpleNamespace(owner_id="member", enabled=True, api_key="fixture", base_url="http://127.0.0.1:9100")
        db.get.return_value = record
        provider = {"base_url": "https://models.example/v1", "api_key": "fixture", "api_format": "anthropic"}
        config = {"features": {"own_key": True}, "model": {"default": "fixture"}}
        with patch.object(models, "get_provider", return_value=provider), \
                patch.object(runtime, "get_provider", return_value=provider), \
                patch.object(runtime, "get_cfg", return_value=config), \
                patch.object(models, "get_cfg", return_value=config):
            calls = [lambda: models.create_model(models.ModelIn(label="fixture", model="fixture", api_key="fixture",
                        base_url=record.base_url), user, db),
                     lambda: models.patch_model("existing", models.ModelIn(label="new label"), user, db),
                     lambda: models.resolve(db, user, "existing")]
            for call in calls:
                with self.assertRaises(models.HTTPException) as error:
                    call()
                self.assertEqual(error.exception.status_code, 403)
        db.add.assert_not_called()
        db.commit.assert_not_called()

    async def test_unapproved_model_test_never_calls_provider(self):
        from app import runtime
        user = SimpleNamespace(is_admin=False, id="member")
        db = MagicMock()
        db.scalars.return_value = []
        provider = {"base_url": "https://models.example/v1", "api_key": "fixture", "api_format": "anthropic"}
        config = {"features": {"own_key": True}}
        with patch.object(models, "get_provider", return_value=provider), \
                patch.object(runtime, "get_provider", return_value=provider), \
                patch.object(runtime, "get_cfg", return_value=config), \
                patch.object(models, "get_cfg", return_value=config), \
                patch.object(models, "complete_text") as call:
            with self.assertRaises(models.HTTPException) as error:
                await models.test_model(models.TestIn(model="fixture", api_key="fixture",
                    base_url="http://[::1]:9100"), user, db)
            self.assertEqual(error.exception.status_code, 403)
            call.assert_not_called()

    async def test_inflight_member_request_is_revalidated_before_network(self):
        from app.agent import llm, model_policy
        with patch.object(llm, "get_settings", return_value=SimpleNamespace(llm_mock=False)), \
                patch.object(model_policy, "validate_member_destination", side_effect=PermissionError("revoked")), \
                patch.object(llm.httpx, "AsyncClient") as client:
            with self.assertLogs("app.agent.llm", level="WARNING"), self.assertRaises(llm.UpstreamError):
                _ = [chunk async for chunk in llm.stream_messages({}, {"base_url": "https://revoked.example/v1",
                    "api_format": "anthropic", "api_key": "fixture", "_member": True})]
            client.assert_not_called()

    async def test_disabled_personal_models_cannot_use_test_endpoint(self):
        user = SimpleNamespace(is_admin=False, id="member")
        with patch.object(models, "get_cfg", return_value={"features": {"own_key": False}}), \
                patch.object(models, "get_provider", return_value={"base_url": "https://models.example/v1",
                      "api_key": "fixture", "api_format": "anthropic"}), \
                patch.object(models, "get_settings", return_value=SimpleNamespace(llm_mock=True)):
            with self.assertRaises(models.HTTPException) as error:
                await models.test_model(models.TestIn(model="fixture"), user, None)
        self.assertEqual(error.exception.status_code, 403)

    async def test_member_destination_must_be_operator_approved(self):
        from app.agent.model_policy import member_base_url
        approved = ["https://models.example/coding/v1"]
        for base in ("http://127.0.0.1:9100", "http://10.0.0.1:9100", "http://[::1]:9100",
                     "https://unapproved.example/v1", "https://models.example/another/v1"):
            with self.subTest(base=base), self.assertRaises(PermissionError):
                member_base_url(base, approved)
        self.assertEqual(member_base_url("https://models.example/coding/", approved), approved[0])
        self.assertEqual(member_base_url("http://127.0.0.1:9100", ["http://127.0.0.1:9100/v1"]),
                         "http://127.0.0.1:9100/v1")

    async def test_model_urls_cannot_contain_credentials_or_query_strings(self):
        for base in ("https://user:password@models.example", "https://models.example?key=fixture"):
            with self.subTest(base=base), self.assertRaises(models.HTTPException):
                models._clean(models.ModelIn(base_url=base))


@unittest.skipUnless(sys.platform == "linux", "Linux process group regression")
class ProcessGroupTests(unittest.TestCase):
    def test_reaped_process_during_status_read_is_not_running(self):
        with patch.object(Path,'read_text',side_effect=ProcessLookupError(3,'No such process')):
            self.assertFalse(self.child_is_running(12345))

    def setUp(self):
        parent = ROOT / "outputs/test-release"
        parent.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(dir=parent))

    def test_spawn_runner_starts_a_new_session(self):
        with patch.object(sandbox, "get_settings", return_value=SimpleNamespace(sandbox_driver="local")), \
                patch.object(sandbox.subprocess, "Popen") as spawn:
            sandbox.spawn_runner("fixture", self.folder)
        self.assertTrue(spawn.call_args.kwargs.get("start_new_session", False))

    def child_is_running(self, pid):
        status = Path(f"/proc/{pid}/stat")
        try:
            return status.read_text().split(") ", 1)[1].split()[0] != "Z"
        except (FileNotFoundError, ProcessLookupError):
            return False

    def exercise_tree(self, parent_exits):
        pidfile = self.folder / "child.pid"
        source = ("import pathlib,subprocess,sys,time; "
                  "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
                  "pathlib.Path(sys.argv[1]).write_text(str(p.pid)); "
                  + ("" if parent_exits else "time.sleep(60)"))
        proc = subprocess.Popen([sys.executable, "-c", source, str(pidfile)], start_new_session=True)
        child = None
        try:
            deadline = time.monotonic() + 5
            while not pidfile.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(pidfile.exists(), "Fixture child did not start")
            child = int(pidfile.read_text())
            if parent_exits:
                proc.wait(timeout=5)
            sandbox.kill_tree(proc)
            deadline = time.monotonic() + 3
            while self.child_is_running(child) and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertFalse(self.child_is_running(child), "Descendant survived forced cancellation")
        finally:
            # Only processes from this test's new session are stopped; no file deletion.
            if child is not None and self.child_is_running(child):
                os.kill(child, signal.SIGKILL)
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)

    def test_forced_stop_ends_descendant(self):
        self.exercise_tree(False)

    def test_forced_stop_ends_descendant_after_leader_exits(self):
        self.exercise_tree(True)

    def test_manager_timeout_finishes_when_exited_runner_leaves_stdout_open(self):
        from app.agent.hub import RunContext
        pidfile = self.folder / "held-pipe.pid"
        source = ("import pathlib,subprocess,sys; sys.stdin.readline(); "
                  "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
                  "pathlib.Path(sys.argv[1]).write_text(str(p.pid))")
        process = subprocess.Popen([sys.executable, "-c", source, str(pidfile)], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        ctx = RunContext("run", "token", "user", "conversation", None, "qa", "none", "fixture", .05, 1,
                         workspace=str(self.folder))
        ctx._job, ctx._skills, ctx._patch_file = {}, {}, MagicMock()
        errors = []
        def drive():
            try:
                manager._drive(ctx)
            except Exception:
                errors.append(traceback.format_exc())
        thread = threading.Thread(target=drive, daemon=True)
        try:
            with patch.object(sandbox, "spawn_runner", return_value=process), \
                    patch.object(sandbox, "touch"), patch.object(manager, "_finalize") as finalize, \
                    patch.object(manager, "get_settings", return_value=SimpleNamespace(run_debug=False)):
                thread.start()
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive(), "Manager never finished after the runner exited with held stdout")
                self.assertEqual(errors, [])
                self.assertEqual(finalize.call_args.kwargs["status"], "timeout")
        finally:
            if pidfile.exists():
                child = int(pidfile.read_text())
                if self.child_is_running(child):
                    os.kill(child, signal.SIGKILL)
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            thread.join(timeout=3)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()


if __name__ == "__main__":
    unittest.main()
