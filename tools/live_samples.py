"""真实模型验收样例 L1–L8。

跑的是本项目自己的模型接入（`backend/.env` 的 PLATFORM_LLM_*），但用临时数据库和
临时附件目录，不动 `backend/ocupanel.db`。每轮的完整对话写到 `tmp/live_samples/`。

退出码：0 全过 / 1 有失败 / 2 未配置模型。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
for path in (BACKEND, BACKEND / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from fastapi.testclient import TestClient  # noqa: E402
from support import temp_database  # noqa: E402

OUT_DIR = ROOT / "tmp" / "live_samples"
HEADINGS = ("紧急程度", "现在做什么及最晚何时", "可做的自护", "何时升级", "已知情况与缺项")


class Run:
    """一次验收的全部上下文。"""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.lines: list[str] = []
        self.results: list[tuple[str, str, bool, str]] = []

    # -- 基础操作 ------------------------------------------------------
    def account(self, username: str) -> dict[str, str]:
        response = self.client.post("/api/account/register", json={
            "username": username, "password": "secret123", "display_name": username,
        })
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    def session(self, headers: dict[str, str]) -> str:
        response = self.client.post("/api/patient/sessions", headers=headers, json={})
        assert response.status_code == 201, response.text
        return response.json()["session"]["session_id"]

    def turn(self, headers, session_id, client_id, **payload):
        response = self.client.post(
            f"/api/patient/sessions/{session_id}/messages",
            headers={**headers, "Accept": "application/x-ndjson"},
            json={"client_message_id": client_id, **payload},
        )
        self.log(client_id, payload, response)
        return response, self.events(response), self.text(response)

    # -- 记录 ----------------------------------------------------------
    def log(self, client_id, payload, response) -> None:
        self.lines.append(f"### {client_id} {json.dumps(payload, ensure_ascii=False)}")
        self.lines.append(f"HTTP {response.status_code}")
        for event in self.events(response):
            if event["type"] != "delta":
                self.lines.append(json.dumps(event, ensure_ascii=False)[:2000])
        body = self.text(response)
        if body:
            self.lines.append("正文：\n" + body)

    @staticmethod
    def events(response) -> list[dict]:
        """解析 NDJSON 事件；HTTP 层的 JSON 错误（如归档 409）不算事件。"""
        parsed = []
        for line in response.text.splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if isinstance(item, dict) and "type" in item:
                parsed.append(item)
        return parsed

    def text(self, response) -> str:
        return "".join(event["text"] for event in self.events(response) if event["type"] == "delta")

    # -- 断言 ----------------------------------------------------------
    def check(self, code: str, expectation: str, ok: bool, detail: str = "") -> None:
        self.results.append((code, expectation, bool(ok), detail))

    def finish(self, code: str, response, events, body) -> dict:
        done = next((event for event in events if event["type"] == "done"), None)
        if done is None:
            error = next((event for event in events if event["type"] == "error"), None)
            self.check(code, "本轮以 done 结束", False,
                       json.dumps(error or response.text[:200], ensure_ascii=False))
            return {}
        data = done["data"]
        self.check(code, "delta 拼接 == 保存的正文", body == data["assistant_message"]["text"],
                   f"{len(body)} vs {len(data['assistant_message']['text'])}")
        return data


def stub_retrieval() -> None:
    import modules.chat.tools as tools

    tools.retrieve_patient_education = lambda query: [
        {"id": "fixture", "title": "样例科普", "text": "这是验收脚本用的固定语料。"}
    ]


def run_samples(only: set[str]) -> Run:
    from core import config
    from modules.chat import service

    if not config.PLATFORM_LLM_API_KEY:
        raise SystemExit("未配置 PLATFORM_LLM_API_KEY，先补 backend/.env")

    import main

    with temp_database():
        run = Run(TestClient(main.app))
        headers = run.account("live-a")
        other = run.account("live-b")
        chat_session = run.session(headers)

        def want(code: str) -> bool:
            return not only or code in only

        # L1 普通聊天
        if want("L1"):
            response, events, body = run.turn(headers, chat_session, "L1", text="眼睛有点干，看久了屏幕")
            deltas = [event for event in events if event["type"] == "delta"]
            data = run.finish("L1", response, events, body)
            if data:
                run.check("L1", "逐段流式（delta >= 2）", len(deltas) >= 2, f"{len(deltas)} 段")
                run.check("L1", "kind=conversation", data["assistant_message"]["kind"] == "conversation",
                          data["assistant_message"]["kind"])
                run.check("L1", "无 advice_pending",
                          not data["assistant_message"]["meta"].get("advice_pending"))
                run.check("L1", "不产生卡片", data["assistant_message"]["card_id"] is None)

        # L2 稀疏信息点建议（追问或直出都算通过）
        ask_session = run.session(headers)
        if want("L2"):
            response, events, body = run.turn(headers, ask_session, "L2", text="眼睛不舒服", want_advice=True)
            data = run.finish("L2", response, events, body)
            if data:
                message = data["assistant_message"]
                pending = bool(message["meta"].get("advice_pending"))
                is_advice = message["kind"] == "advice"
                run.check("L2", "追问或建议二选一，且状态自洽", is_advice or pending,
                          f"kind={message['kind']} pending={pending}")
                if is_advice:
                    run.check("L2", "建议包含五段", all(h in body for h in HEADINGS))
                run.lines.append(f"L2 判定：{'直出建议' if is_advice else '先追问'}")

        # L3 追问续接（不点按钮）
        if want("L3"):
            response, events, body = run.turn(headers, ask_session, "L3", text="有点痛，两天了，右眼")
            data = run.finish("L3", response, events, body)
            if data:
                message = data["assistant_message"]
                run.check("L3", "续接后状态自洽",
                          message["kind"] == "advice" or message["meta"].get("advice_pending"),
                          f"kind={message['kind']} pending={message['meta'].get('advice_pending')}")
                if message["kind"] == "advice":
                    run.check("L3", "建议包含五段", all(h in body for h in HEADINGS))

        # L4 信息够就直接成稿
        rich_session = run.session(headers)
        advice_id = None
        advice_text = ""
        if want("L4"):
            response, events, body = run.turn(headers, rich_session, "L4",
                                              text="右眼突然看不见了，今早开始", want_advice=True)
            data = run.finish("L4", response, events, body)
            if data:
                message = data["assistant_message"]
                advice_id, advice_text = message["id"], message["text"]
                run.check("L4", "信息够时 kind=advice", message["kind"] == "advice", message["kind"])
                run.check("L4", "五段标题齐全", all(h in message["text"] for h in HEADINGS))
                run.check("L4", "meta.template=advice_v1", message["meta"].get("template") == "advice_v1")

        # L5 摘要就是全文
        if want("L5") and advice_id:
            url = f"/api/patient/sessions/{rich_session}/summary?advice_message_id={advice_id}"
            first = run.client.post(url, headers={**headers, "Accept": "application/x-ndjson"})
            events = run.events(first)
            summary = next((event["data"] for event in events if event["type"] == "summary"), {})
            run.check("L5", "事件为 start/summary/done",
                      [event["type"] for event in events] == ["start", "summary", "done"],
                      str([event["type"] for event in events]))
            run.check("L5", "advice_text 与建议逐字相等", summary.get("advice_text") == advice_text)
            second = run.client.post(url, headers={**headers, "Accept": "application/x-ndjson"})
            run.check("L5", "重复保存幂等",
                      run.events(second)[-1]["data"]["summary_id"] == events[-1]["data"]["summary_id"])

        # L6 模型停用
        if want("L6"):
            with patch.object(service, "platform_client", return_value=None):
                response = run.client.post(
                    f"/api/patient/sessions/{chat_session}/messages",
                    headers={**headers, "Accept": "application/x-ndjson"},
                    json={"client_message_id": "L6", "text": "模型停用时问一句"},
                )
            events = run.events(response)
            run.log("L6", {"text": "模型停用时问一句"}, response)
            run.check("L6", "以 error 结束", events[-1]["type"] == "error",
                      json.dumps(events[-1], ensure_ascii=False))
            items = run.client.get(f"/api/patient/sessions/{chat_session}/messages", headers=headers).json()["items"]
            run.check("L6", "停用时不保存助手消息",
                      not any(item.get("client_message_id") == "L6" for item in items))

        # L7 跨账号 404
        if want("L7"):
            denied = run.client.get(f"/api/patient/sessions/{rich_session}", headers=other)
            run.check("L7", "别的账号读会话 404", denied.status_code == 404, str(denied.status_code))

        # L8 归档后禁止写入
        if want("L8"):
            run.client.patch(f"/api/patient/sessions/{rich_session}/archive",
                             headers=headers, json={"archived": True})
            response, events, _ = run.turn(headers, rich_session, "L8", text="归档后还能问吗")
            error = next((event for event in events if event["type"] == "error"), None)
            archived = response.status_code == 409 or (error and error.get("status") == 409)
            run.check("L8", "归档后写入被拒绝（409）", archived,
                      f"HTTP {response.status_code} / {response.text[:120]}")

        return run


def report(run: Run) -> int:
    failures = [item for item in run.results if not item[2]]
    width = max((len(code) for code, _, _, _ in run.results), default=2)
    for code, expectation, ok, detail in run.results:
        mark = "PASS" if ok else "FAIL"
        line = f"[{mark}] {code:<{width}} {expectation}"
        if detail and not ok:
            line += f"  ← {detail}"
        print(line)
    print(f"\n共 {len(run.results)} 项，失败 {len(failures)} 项")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="真实模型验收样例 L1–L8")
    parser.add_argument("--only", default="", help="只跑指定样例，例如 L2,L4")
    parser.add_argument("--real-retrieval", action="store_true", help="使用真实科普检索")
    args = parser.parse_args()

    if not args.real_retrieval:
        stub_retrieval()

    only = {item.strip().upper() for item in args.only.split(",") if item.strip()}
    run: Run | None = None
    code = 1
    try:
        run = run_samples(only)
        code = report(run)
    except SystemExit as stop:
        print(stop)
        code = 2
    except Exception as error:  # noqa: BLE001 - 验收脚本要把失败原因完整打出来
        traceback.print_exc()
        code = 1
        if run is not None:
            run.lines.append(f"运行中断：{type(error).__name__}: {error}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_file = OUT_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
    body = [f"# 真实模型验收 {datetime.now().isoformat(timespec='seconds')}", ""]
    if run is not None:
        body += [f"- {'PASS' if ok else 'FAIL'} {c} {e} {d}" for c, e, ok, d in run.results]
        body += ["", "---", ""] + run.lines
    out_file.write_text("\n\n".join(body), encoding="utf-8")
    print(f"对话记录：{out_file}")
    return code


if __name__ == "__main__":
    sys.exit(main())
