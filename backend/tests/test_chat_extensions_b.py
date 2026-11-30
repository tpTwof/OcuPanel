"""聊天扩展 B 批回归：引用、更正、幂等与 AI 标识。"""

from __future__ import annotations

import json
import unittest

from test_chat_routes import ApiTestCase

from modules.chat import repository as repo


class ChatExtensionsBTests(ApiTestCase):
    def _account_session(self, username: str, text: str = "右眼有点干") -> tuple[dict, str]:
        account = self.account(username)
        headers = {"Authorization": f"Bearer {account['token']}"}
        created = self.intake(headers, "眼睛不适")
        self.assertEqual(created.status_code, 200, created.text)
        return headers, created.json()["session"]["session_id"]

    def _owned_session(self, key: str = "message-owner") -> tuple[dict, str]:
        if not hasattr(self, "_owners"):
            self._owners = {}
        if key not in self._owners:
            self._owners[key] = self.login_headers(key)
        headers = self._owners[key]
        created = self.client.post("/api/patient/sessions", json={}, headers=headers)
        self.assertEqual(created.status_code, 201, created.text)
        return headers, created.json()["session"]["session_id"]

    def _send(self, sid: str, headers: dict, mid: str, **payload):
        """发一轮对话；done 返回数据，error 返回同状态的包装对象。"""
        response = self.client.post(
            f"/api/patient/sessions/{sid}/messages",
            headers={**headers, "Accept": "application/x-ndjson"},
            json={"client_message_id": mid, **payload},
        )
        if response.status_code != 200:
            return response
        events = [json.loads(line) for line in response.text.splitlines()]
        last = events[-1]
        if last["type"] != "done":
            return _JsonResult({"detail": last.get("detail")}, status=last.get("status", 500))
        return _JsonResult(last["data"])


class _JsonResult:
    """把一次流式请求的结果包装成旧的 Response 形状，供断言沿用。"""

    def __init__(self, data, status=200):
        self.status_code = status
        self.text = json.dumps(data, ensure_ascii=False)
        self._data = data

    def json(self):
        return self._data

    def __getitem__(self, key):
        return self._data[key]
