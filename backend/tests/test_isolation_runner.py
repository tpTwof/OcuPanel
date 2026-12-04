"""一键隔离检查（tools/check_isolation.py --spawn）的生命周期与回收测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import threading
import time
from unittest import TestCase
from unittest.mock import patch

import support  # noqa: F401
from core import db

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "tools" / "check_isolation.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("check_isolation", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class _FakeServer:
    def __init__(self, *, ready: bool = True):
        self.started = False
        self.should_exit = False
        self._ready = ready
        self.sockets = []
        self.exited = threading.Event()

    def run(self, sockets=None):
        self.sockets = list(sockets or [])
        if self._ready:
            self.started = True
        while not self.should_exit:
            time.sleep(0.01)
        self.exited.set()


class IsolationRunnerTests(TestCase):
    def test_spawned_success_uses_temp_db_loopback_and_cleans_up(self):
        mod = _load_module()
        repo_db = db.DB_PATH
        observed = {}

        def factory(sock):
            observed["addr"] = sock.getsockname()
            observed["db_path"] = db.DB_PATH
            observed["sock"] = sock
            server = _FakeServer(ready=True)
            observed["server"] = server
            return server

        def checker(base, *, cleanup=False):
            observed["base"] = base
            observed["cleanup"] = cleanup
            return 0

        code = mod.run_spawned(cleanup=True, server_factory=factory, checker=checker)
        self.assertEqual(code, 0)
        self.assertEqual(observed["addr"][0], "127.0.0.1")
        self.assertGreater(observed["addr"][1], 0)
        self.assertEqual(observed["base"], f"http://127.0.0.1:{observed['addr'][1]}")
        self.assertTrue(observed["cleanup"])
        self.assertNotEqual(observed["db_path"], repo_db)
        self.assertTrue(observed["server"].should_exit)
        self.assertTrue(observed["server"].exited.is_set())
        self.assertEqual(observed["sock"].fileno(), -1)
        self.assertFalse(observed["db_path"].parent.exists())

    def test_spawned_check_failure_returns_nonzero_and_cleans_up(self):
        mod = _load_module()
        observed = {}

        def factory(sock):
            observed["db_path"] = db.DB_PATH
            observed["sock"] = sock
            server = _FakeServer(ready=True)
            observed["server"] = server
            return server

        code = mod.run_spawned(server_factory=factory, checker=lambda base, cleanup=False: 1)
        self.assertEqual(code, 1)
        self.assertTrue(observed["server"].should_exit)
        self.assertTrue(observed["server"].exited.is_set())
        self.assertEqual(observed["sock"].fileno(), -1)
        self.assertFalse(observed["db_path"].parent.exists())

    def test_spawned_ready_timeout_returns_nonzero_and_cleans_up(self):
        mod = _load_module()
        observed = {}

        def factory(sock):
            observed["db_path"] = db.DB_PATH
            observed["sock"] = sock
            server = _FakeServer(ready=False)
            observed["server"] = server
            return server

        called = False

        def checker(base, cleanup=False):
            nonlocal called
            called = True
            return 0

        code = mod.run_spawned(ready_timeout=0.1, server_factory=factory, checker=checker)
        self.assertEqual(code, 1)
        self.assertFalse(called)
        self.assertTrue(observed["server"].should_exit)
        self.assertTrue(observed["server"].exited.is_set())
        self.assertEqual(observed["sock"].fileno(), -1)
        self.assertFalse(observed["db_path"].parent.exists())

    def test_manual_base_mode_preserves_direct_run_checks(self):
        mod = _load_module()
        with patch.object(mod, "run_checks", return_value=0) as mocked:
            code = mod.main(["--base", "http://127.0.0.1:8010", "--cleanup"])
        self.assertEqual(code, 0)
        mocked.assert_called_once_with("http://127.0.0.1:8010", cleanup=True)
