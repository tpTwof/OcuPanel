"""账号隔离验收脚本：确认平台登录边界与账号记录隔离。

重点不是"能不能读到自己"，而是"能不能碰到别人的"——尤其是删除。
所有请求都走真实 HTTP，不直接动数据库。

用法（已启动服务）：
    python tools/check_isolation.py
    python tools/check_isolation.py --base http://127.0.0.1:8010
    python tools/check_isolation.py --cleanup   # 额外删除本次创建的记录

用法（一键临时服务，无需预启动后端、不读写仓库库、禁用外部模型）：
    python tools/check_isolation.py --spawn
    python tools/check_isolation.py --spawn --cleanup

退出码 0 表示全部通过，1 表示有失败项或启动超时。

注意：账号本身没有删除接口，`--cleanup` 只清理问询记录；测试账号会留在库里，
名字带 `iso-a-` / `iso-b-` 前缀与时间戳，方便手工辨认与清理。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

TIMEOUT = 15
DEFAULT_READY_TIMEOUT = 15.0
DEFAULT_SHUTDOWN_TIMEOUT = 5.0


def request(base, method, path, token=None, body=None, headers=None, *, direct: bool = False):
    url = f"{base.rstrip('/')}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if direct else None
    try:
        cm = opener.open(req, timeout=TIMEOUT) if opener is not None else urllib.request.urlopen(req, timeout=TIMEOUT)
        with cm as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            payload = {"detail": raw.decode(errors="replace")}
        return exc.code, payload


def run_checks(base: str, *, cleanup: bool = False, direct: bool = False) -> int:
    stamp = str(int(time.time()))
    results: list[tuple[bool, str]] = []

    def check(ok: bool, label: str) -> None:
        results.append((ok, label))
        print(("  OK   " if ok else "  FAIL ") + label)

    def req(method, path, token=None, body=None, headers=None):
        return request(base, method, path, token=token, body=body, headers=headers, direct=direct)

    def register(name: str) -> str:
        status, body = req(
            "POST", "/api/account/register",
            body={"username": name, "password": "secret123", "display_name": name},
        )
        if status != 200:
            raise SystemExit(f"注册失败（{status}）：{body}")
        return body["token"]

    print("1) 生成两个账号并各自建立一条问询")
    token_a = register(f"iso-a-{stamp}")
    token_b = register(f"iso-b-{stamp}")
    status, created_a = req(
        "POST", "/api/patient/sessions",
        token=token_a, body={"title": "验收会话 A"},
    )
    check(status == 201, "账号 A 可以创建会话")
    session_a = created_a["session"]["session_id"]
    status, created_b = req(
        "POST", "/api/patient/sessions",
        token=token_b, body={"title": "验收会话 B"},
    )
    check(status == 201, "账号 B 可以创建会话")
    session_b = created_b["session"]["session_id"]

    print("2) 跨账号读取与删除必须失败")
    status, _ = req("GET", f"/api/patient/sessions/{session_a}", token=token_b)
    check(status == 404, "B 读 A 的记录返回 404（不区分'不存在'与'不是你的'）")
    status, _ = req(
        "PATCH", f"/api/patient/sessions/{session_a}",
        token=token_b, body={"title": "越权修改"},
    )
    check(status == 404, "B 不能修改 A 的记录")
    status, _ = req("DELETE", f"/api/patient/sessions/{session_a}", token=token_b)
    check(status == 404, "B 不能删除 A 的记录")

    print("3) 未登录与旧访客凭据均无法访问业务")
    for headers in ({}, {"X-Patient-Key": "retired-guest-key"}, {"Authorization": "Bearer expired"}):
        status, _ = req("GET", f"/api/patient/sessions/{session_a}", headers=headers)
        check(status == 401, "会话详情要求有效账号")
        status, _ = req("POST", "/api/patient/sessions", body={}, headers=headers)
        check(status == 401, "创建会话要求有效账号")

    print("4) 历史与导出只包含自己的记录")
    status, listing = req("GET", "/api/patient/sessions", token=token_a)
    own = [item["session_id"] for item in listing.get("items", [])]
    check(status == 200 and session_a in own, "A 的历史里有自己的记录")
    check(session_b not in own, "A 的历史里没有 B 的记录")
    status, exported = req("GET", "/api/patient/export", token=token_a)
    exported_ids = [
        item["session"]["session_id"] for item in exported.get("sessions", [])
    ]
    check(status == 200 and session_a in exported_ids, "A 的导出含自己的记录")
    check(session_b not in exported_ids, "A 的导出不含 B 的记录")

    print("5) 已下线的旧接口不再可用")
    for method, path in (
        ("GET", "/api/chat/conversations"),
        ("POST", f"/api/patient/sessions/{session_a}/answers"),
        ("POST", "/api/report-jobs"),
        ("GET", "/api/screening/cases"),
        ("PUT", "/api/account/llm"),
    ):
        status, _ = req(method, path, token=token_a)
        check(status == 410, f"{method} {path} 返回 410")

    if cleanup:
        print("6) 清理本次创建的问询记录")
        for session_id, token in ((session_a, token_a), (session_b, token_b)):
            status, _ = req(
                "DELETE", f"/api/patient/sessions/{session_id}",
                token=token,
            )
            check(status == 200, f"删除 {session_id[:8]}…")

    failed = [label for ok, label in results if not ok]
    print()
    if failed:
        print(f"未通过 {len(failed)} 项：")
        for label in failed:
            print(f" - {label}")
        return 1
    print(f"全部通过（{len(results)} 项）")
    return 0


def _bind_loopback_socket() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(64)
    return sock


def _serve_temp_db(db_path: Path, ready_file: Path) -> int:
    """独立子进程入口：用临时 SQLite 与离线夹具在 127.0.0.1 随机端口运行 FastAPI。"""
    repo_root = Path(__file__).resolve().parents[1]
    for path in (repo_root / "backend" / "tests", repo_root / "backend"):
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)
    from unittest.mock import patch
    import uvicorn
    from core import db
    from database import init_db
    from support import offline_services

    with patch.object(db, "DB_PATH", db_path), offline_services():
        init_db()
        from main import app

        sock = _bind_loopback_socket()
        port = sock.getsockname()[1]

        class _NotifyingServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                if self.started:
                    ready_file.write_text(str(port), encoding="utf-8")

        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server = _NotifyingServer(config)
        try:
            server.run(sockets=[sock])
        finally:
            sock.close()
    return 0


def _spawn_server_process(db_path: Path, ready_file: Path) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--serve-temp-db",
            str(db_path),
            "--ready-file",
            str(ready_file),
        ],
    )


def _wait_ready_port(proc: subprocess.Popen, ready_file: Path, timeout: float) -> int | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if ready_file.exists():
            text = ready_file.read_text(encoding="utf-8").strip()
            if text.isdigit():
                return int(text)
        if proc.poll() is not None:
            return None
        time.sleep(0.05)
    return None


def _stop_process(proc: subprocess.Popen, timeout: float) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=timeout)


def run_spawned(
    *,
    cleanup: bool = False,
    ready_timeout: float = DEFAULT_READY_TIMEOUT,
    shutdown_timeout: float = DEFAULT_SHUTDOWN_TIMEOUT,
    process_factory=_spawn_server_process,
    checker=run_checks,
) -> int:
    """父进程掌管临时目录，独立子进程运行临时回环服务，确保子进程完全退出后再清理目录。"""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        db_path = root / "ocupanel.db"
        ready_file = root / "ready.port"
        proc = process_factory(db_path, ready_file)
        try:
            port = _wait_ready_port(proc, ready_file, ready_timeout)
            if port is None:
                print(f"临时服务启动超时（>{ready_timeout:.1f}s）或提前退出", file=sys.stderr)
                return 1
            return checker(f"http://127.0.0.1:{port}", cleanup=cleanup, direct=True)
        finally:
            _stop_process(proc, shutdown_timeout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--cleanup", action="store_true")
    parser.add_argument("--spawn", action="store_true", help="使用临时 SQLite 与离线夹具在回环随机端口启动独立子进程服务")
    parser.add_argument("--ready-timeout", type=float, default=DEFAULT_READY_TIMEOUT)
    parser.add_argument("--serve-temp-db", help=argparse.SUPPRESS)
    parser.add_argument("--ready-file", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.serve_temp_db:
        if not args.ready_file:
            raise SystemExit("--serve-temp-db requires --ready-file")
        return _serve_temp_db(Path(args.serve_temp_db), Path(args.ready_file))
    if args.spawn:
        return run_spawned(cleanup=args.cleanup, ready_timeout=args.ready_timeout)
    return run_checks(args.base, cleanup=args.cleanup)


if __name__ == "__main__":
    sys.exit(main())
