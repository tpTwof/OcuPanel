"""账号隔离验收脚本：确认患者记录不会跨账号、跨匿名会话泄露。

重点不是"能不能读到自己"，而是"能不能碰到别人的"——尤其是删除。
所有请求都走真实 HTTP，不直接动数据库。

用法（服务已启动）：
    python tools/check_isolation.py
    python tools/check_isolation.py --base http://127.0.0.1:8010
    python tools/check_isolation.py --cleanup   # 额外删除本次创建的记录

退出码 0 表示全部通过，1 表示有失败项。

注意：账号本身没有删除接口，`--cleanup` 只清理问询记录；测试账号会留在库里，
名字带 `iso-a-` / `iso-b-` 前缀与时间戳，方便手工辨认与清理。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

TIMEOUT = 15


def request(base, method, path, token=None, body=None, headers=None):
    url = f"{base.rstrip('/')}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            payload = {"detail": raw.decode(errors="replace")}
        return exc.code, payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--cleanup", action="store_true")
    args = parser.parse_args()

    stamp = str(int(time.time()))
    results: list[tuple[bool, str]] = []

    def check(ok: bool, label: str) -> None:
        results.append((ok, label))
        print(("  OK   " if ok else "  FAIL ") + label)

    def register(name: str) -> str:
        status, body = request(
            args.base, "POST", "/api/account/register",
            body={"username": name, "password": "secret123", "display_name": name},
        )
        if status != 200:
            raise SystemExit(f"注册失败（{status}）：{body}")
        return body["token"]

    print("1) 生成两个账号并各自建立一条问询")
    token_a = register(f"iso-a-{stamp}")
    token_b = register(f"iso-b-{stamp}")
    status, created_a = request(
        args.base, "POST", "/api/patient/intake",
        token=token_a, body={"text": "看屏幕久了眼睛干"},
    )
    check(status == 200, "账号 A 可以创建问询")
    session_a = created_a["session"]["session_id"]
    status, _ = request(
        args.base, "POST", "/api/patient/intake",
        token=token_b, body={"text": "眼睛有点痒"},
    )
    check(status == 200, "账号 B 可以创建问询")

    print("2) 跨账号读取与删除必须失败")
    status, _ = request(args.base, "GET", f"/api/patient/sessions/{session_a}", token=token_b)
    check(status == 404, "B 读 A 的记录返回 404（不区分'不存在'与'不是你的'）")
    status, _ = request(
        args.base, "POST", f"/api/patient/sessions/{session_a}/answers",
        token=token_b, body={"answers": {"pain": "no"}},
    )
    check(status == 404, "B 不能替 A 补充回答")
    status, _ = request(args.base, "DELETE", f"/api/patient/sessions/{session_a}", token=token_b)
    check(status == 404, "B 不能删除 A 的记录")

    print("3) 匿名记录只能凭本机密钥访问")
    status, guest = request(
        args.base, "POST", "/api/patient/intake", body={"flags": ["curtain"]},
    )
    check(status == 200, "未登录也能提交急症选项")
    guest_id = guest["session"]["session_id"]
    guest_key = guest["guest_key"]
    status, _ = request(args.base, "GET", f"/api/patient/sessions/{guest_id}")
    check(status == 404, "没有密钥读不到匿名记录")
    status, _ = request(
        args.base, "GET", f"/api/patient/sessions/{guest_id}",
        headers={"X-Patient-Key": "wrong-key"},
    )
    check(status == 404, "错误的密钥读不到匿名记录")
    status, _ = request(
        args.base, "GET", f"/api/patient/sessions/{guest_id}",
        headers={"X-Patient-Key": guest_key},
    )
    check(status == 200, "本人密钥可以读回匿名记录")

    print("4) 历史与导出只包含自己的记录")
    status, listing = request(args.base, "GET", "/api/patient/sessions", token=token_a)
    own = [item["session_id"] for item in listing.get("items", [])]
    check(status == 200 and session_a in own, "A 的历史里有自己的记录")
    check(guest_id not in own, "A 的历史里没有匿名记录")
    status, exported = request(args.base, "GET", "/api/patient/export", token=token_a)
    exported_ids = [
        item["session"]["session_id"] for item in exported.get("sessions", [])
    ]
    check(status == 200 and session_a in exported_ids, "A 的导出含自己的记录")
    check(guest_id not in exported_ids, "A 的导出不含匿名记录")

    print("5) 已下线的旧接口不再可用")
    for method, path in (
        ("GET", "/api/chat/conversations"),
        ("POST", "/api/report-jobs"),
        ("GET", "/api/screening/cases"),
        ("PUT", "/api/account/llm"),
    ):
        status, _ = request(args.base, method, path, token=token_a)
        check(status == 410, f"{method} {path} 返回 410")

    if args.cleanup:
        print("6) 清理本次创建的问询记录")
        for session_id, token, key in (
            (session_a, token_a, None),
            (guest_id, None, guest_key),
        ):
            headers = {"X-Patient-Key": key} if key else None
            status, _ = request(
                args.base, "DELETE", f"/api/patient/sessions/{session_id}",
                token=token, headers=headers,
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


if __name__ == "__main__":
    sys.exit(main())
