"""Exercise configuration consumers and the real scheduler without DB/model calls."""
import ast
from contextlib import contextmanager
import os
from pathlib import Path
import runpy
import threading
import time
import traceback
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import patch

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'metabolic-agent/backend/app'


def settings_from(values=None):
    settings_class = runpy.run_path(str(APP / 'config.py'))['Settings']
    with patch.dict(os.environ):
        for name in ('MAX_CONCURRENT_RUNS', 'max_concurrent_runs',
                     'MAX_CONCURRENT_PER_USER', 'max_concurrent_per_user'):
            os.environ.pop(name, None)
        supplied = {key.lower(): value for key, value in (values or {}).items() if value not in ('', None)}
        return settings_class(_env_file=None, **supplied)


def runtime_for(settings, saved=None):
    rows = [SimpleNamespace(key=key, value=value) for key, value in (saved or {}).items()]

    class ReadSession:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def query(self, _model):
            return SimpleNamespace(all=lambda: rows)

    source = ast.parse((APP / 'runtime.py').read_text())
    nodes = [node for node in source.body if
             isinstance(node, ast.Assign) and any(getattr(target, 'id', '') == 'PERSONA' for target in node.targets)
             or isinstance(node, ast.AnnAssign) and getattr(node.target, 'id', '') == 'DEFAULTS'
             or isinstance(node, ast.FunctionDef) and node.name == 'get_cfg']
    namespace = {'Any': Any, 'time': time, 'get_settings': lambda: settings,
                 'SessionLocal': ReadSession, 'Setting': object,
                 '_cache': {'at': 0.0, 'value': None}}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(APP / 'runtime.py'), 'exec'), namespace)
    return namespace['get_cfg']


def scheduler_for(get_cfg):
    source = ast.parse((APP / 'agent/manager.py').read_text())
    node = next(node for node in source.body if isinstance(node, ast.ClassDef) and node.name == '_Slots')
    namespace = {'threading': threading, 'get_cfg': get_cfg}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(APP / 'agent/manager.py'), 'exec'), namespace)
    return namespace['_Slots']()


def wait_until(predicate, seconds=2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


@contextmanager
def running_workers(scheduler):
    workers = []
    errors = []

    def launch(user_id):
        admitted, finish = threading.Event(), threading.Event()

        def work():
            acquired = False
            try:
                scheduler.acquire(user_id)
                acquired = True
                admitted.set()
                finish.wait(timeout=10)
            except Exception:
                errors.append(traceback.format_exc())
            finally:
                if acquired:
                    scheduler.release(user_id)

        thread = threading.Thread(target=work, daemon=True)
        workers.append((thread, admitted, finish))
        thread.start()
        return admitted, finish

    try:
        yield launch
    finally:
        for _, _, finish in workers:
            finish.set()
        for thread, _, _ in workers:
            thread.join(timeout=3)
        if errors:
            raise AssertionError('\n'.join(errors))
        if any(thread.is_alive() for thread, _, _ in workers):
            raise AssertionError('Scheduler worker did not leave after releasing all held slots')


class ConcurrencyLimitsTests(unittest.TestCase):
    def assert_six_and_then_queue(self, settings):
        scheduler = scheduler_for(runtime_for(settings))
        with running_workers(scheduler) as launch:
            first_six = [launch(f'user-{i}') for i in range(6)]
            self.assertTrue(wait_until(lambda: scheduler.snapshot()['running'] == 6),
                            f'Six distinct users must get slots; actual {scheduler.snapshot()}')
            seventh, _ = launch('user-6')
            self.assertTrue(wait_until(lambda: scheduler.snapshot()['queued'] == 1 or seventh.is_set()))
            self.assertFalse(seventh.is_set(), 'Seventh run must queue until one of the six releases its slot')
            self.assertEqual(scheduler.snapshot(), {'running': 6, 'queued': 1})
            first_six[0][1].set()
            self.assertTrue(seventh.wait(timeout=2), 'Queued seventh run did not continue after a release')
            self.assertEqual(scheduler.snapshot(), {'running': 6, 'queued': 0})
        self.assertEqual(scheduler.snapshot(), {'running': 0, 'queued': 0})

    def test_fallback_configuration_admits_six_then_queues_seventh(self):
        self.assert_six_and_then_queue(settings_from())

    def test_linux_template_admits_six_then_queues_seventh(self):
        self.assert_six_and_then_queue(settings_from(dotenv_values(ROOT / 'configs/server.env.example')))

    def test_portable_template_admits_six_then_queues_seventh(self):
        self.assert_six_and_then_queue(settings_from(dotenv_values(ROOT / 'metabolic-agent/config.env.example')))

    def test_saved_global_limit_does_not_replace_other_limits(self):
        saved = {'limits': {'concurrent_runs': 6, 'concurrent_per_user': 1,
                            'qa_seconds': 173, 'daily_tokens': 567890}}
        get_cfg = runtime_for(settings_from({'MAX_CONCURRENT_RUNS': '2'}), saved)
        cfg = get_cfg()
        self.assertEqual(cfg['limits']['concurrent_runs'], 6)
        self.assertEqual(cfg['limits']['qa_seconds'], 173)
        self.assertEqual(cfg['limits']['daily_tokens'], 567890)
        self.assertEqual(cfg['limits']['concurrent_per_user'], 1)

    def test_zero_saved_override_inherits_environment_limit(self):
        cfg = runtime_for(settings_from({'MAX_CONCURRENT_RUNS': '6'}),
                          {'limits': {'concurrent_runs': 0}})()
        self.assertEqual(cfg['limits']['concurrent_runs'], 6)

    def test_same_user_still_obeys_independent_per_user_limit(self):
        scheduler = scheduler_for(runtime_for(settings_from({'MAX_CONCURRENT_RUNS': '6',
                                                             'MAX_CONCURRENT_PER_USER': '1'})))
        with running_workers(scheduler) as launch:
            first, release_first = launch('same-user')
            self.assertTrue(first.wait(timeout=2))
            second, _ = launch('same-user')
            self.assertTrue(wait_until(lambda: scheduler.snapshot()['queued'] == 1))
            self.assertFalse(second.is_set())
            self.assertEqual(scheduler.snapshot(), {'running': 1, 'queued': 1})
            release_first.set()
            self.assertTrue(second.wait(timeout=2))


if __name__ == '__main__':
    unittest.main()
