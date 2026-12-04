"""一键隔离检查（tools/check_isolation.py --spawn）的代理直连、子进程生命周期与强制回收测试。"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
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


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


class IsolationRunnerTests(TestCase):
    def test_direct_request_bypasses_http_proxy(self):
        mod = _load_module()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "NO_PROXY": ""}):
                status, payload = mod.request(base, "GET", "/ping", direct=True)
            self.assertEqual(status, 200)
            self.assertEqual(payload, {"ok": True})
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2.0)

    def test_spawned_success_uses_temp_dir_direct_mode_and_stops_subprocess(self):
        mod = _load_module()
        repo_db = db.DB_PATH
        observed = {}

        def factory(db_path, ready_file):
            observed["db_path"] = db_path
            ready_file.write_text("43210", encoding="utf-8")
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            observed["proc"] = proc
            return proc

        def checker(base, *, cleanup=False, direct=False):
            observed["base"] = base
            observed["cleanup"] = cleanup
            observed["direct"] = direct
            return 0

        code = mod.run_spawned(cleanup=True, process_factory=factory, checker=checker)
        self.assertEqual(code, 0)
        self.assertEqual(observed["base"], "http://127.0.0.1:43210")
        self.assertTrue(observed["cleanup"])
        self.assertTrue(observed["direct"])
        self.assertNotEqual(observed["db_path"], repo_db)
        self.assertIsNotNone(observed["proc"].poll())
        self.assertFalse(observed["db_path"].parent.exists())

    def test_spawned_check_failure_kills_uncooperative_child_before_cleanup(self):
        mod = _load_module()
        events = []
        observed = {}

        class _UncooperativeProc:
            def __init__(self, temp_dir: Path):
                self._temp_dir = temp_dir
                self._exited = False
                self._wait_calls = 0

            def poll(self):
                return 0 if self._exited else None

            def terminate(self):
                events.append(("terminate", self._temp_dir.exists()))

            def kill(self):
                events.append(("kill", self._temp_dir.exists()))

            def wait(self, timeout=None):
                self._wait_calls += 1
                if self._wait_calls == 1:
                    events.append(("wait_timeout", timeout, self._temp_dir.exists()))
                    raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)
                events.append(("wait_after_kill", timeout, self._temp_dir.exists()))
                self._exited = True
                return -9

        def factory(db_path, ready_file):
            observed["temp_dir"] = db_path.parent
            ready_file.write_text("43211", encoding="utf-8")
            proc = _UncooperativeProc(db_path.parent)
            observed["proc"] = proc
            return proc

        code = mod.run_spawned(
            shutdown_timeout=0.1,
            process_factory=factory,
            checker=lambda base, cleanup=False, direct=False: 1,
        )
        self.assertEqual(code, 1)
        self.assertEqual(
            events,
            [
                ("terminate", True),
                ("wait_timeout", 0.1, True),
                ("kill", True),
                ("wait_after_kill", None, True),
            ],
        )
        self.assertIsNotNone(observed["proc"].poll())
        self.assertFalse(observed["temp_dir"].exists())

    def test_spawned_ready_timeout_terminates_child_and_cleans_up(self):
        mod = _load_module()
        observed = {}

        def factory(db_path, ready_file):
            observed["db_path"] = db_path
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            observed["proc"] = proc
            return proc

        called = False

        def checker(base, cleanup=False, direct=False):
            nonlocal called
            called = True
            return 0

        code = mod.run_spawned(
            ready_timeout=0.1,
            shutdown_timeout=0.1,
            process_factory=factory,
            checker=checker,
        )
        self.assertEqual(code, 1)
        self.assertFalse(called)
        self.assertIsNotNone(observed["proc"].poll())
        self.assertFalse(observed["db_path"].parent.exists())

    def test_manual_base_mode_preserves_direct_run_checks(self):
        mod = _load_module()
        with patch.object(mod, "run_checks", return_value=0) as mocked:
            code = mod.main(["--base", "http://127.0.0.1:8010", "--cleanup"])
        self.assertEqual(code, 0)
        mocked.assert_called_once_with("http://127.0.0.1:8010", cleanup=True)
