"""患者接口回归：登录、隔离、历史管理与已下线入口。"""

from __future__ import annotations

import unittest
import json
from contextlib import ExitStack
from unittest.mock import patch

import support

from fastapi.testclient import TestClient

import main
from modules.conversation import repository as conversation_repository
from modules.chat import service as chat_service

ALL_NO = {
    "sudden": "no", "vision_loss": "no", "curtain": "no",
    "flashes": "no", "pain": "no", "trauma": "no",
}


class ApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.stack = ExitStack()
        self.stack.enter_context(support.temp_database())
        self.stack.enter_context(support.offline_services())
        self.stack.enter_context(patch.object(chat_service, "platform_client", return_value=TestChatModel()))
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        self.stack.close()

    def account(self, username: str = "api-user") -> dict:
        response = self.client.post(
            "/api/account/register",
            json={"username": username, "password": "secret123", "display_name": username},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def login_headers(self, username: str = "api-user") -> dict[str, str]:
        return {"Authorization": f"Bearer {self.account(username)['token']}"}

    def chat(self, headers, session_id, client_id, **payload):
        """发一轮对话，返回 done 里的数据。"""
        response = self.client.post(
            f"/api/patient/sessions/{session_id}/messages",
            headers={**headers, "Accept": "application/x-ndjson"},
            json={"client_message_id": client_id, **payload},
        )
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(events[-1]["type"], "done", response.text)
        return events[-1]["data"]

    def intake(self, headers, text="眼睛干", **payload):
        """建会话并发第一条消息，返回与旧 JSON 响应同形的结果。"""
        created = self.client.post("/api/patient/sessions", headers=headers,
                                   json={"title": text[:60]})
        self.assertEqual(created.status_code, 201, created.text)
        session_id = created.json()["session"]["session_id"]
        data = self.chat(headers, session_id, "intake-1", text=text, **payload)
        return _JsonResult({**data, "session_id": session_id})

    def summary(self, headers, session_id, advice_message_id=None):
        query = f"?advice_message_id={advice_message_id}" if advice_message_id else ""
        response = self.client.post(
            f"/api/patient/sessions/{session_id}/summary{query}",
            headers={**headers, "Accept": "application/x-ndjson"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual([event["type"] for event in events], ["start", "summary", "done"])
        return _JsonResult({"summary": events[1]["data"],
                            "summary_id": events[-1]["data"]["summary_id"]})


ADVICE_TEXT = (
    "紧急程度\n尽快就医\n\n"
    "现在做什么及最晚何时\n今天到眼科门诊\n\n"
    "可做的自护\n暂无适用的自护建议\n\n"
    "何时升级\n视力突然下降\n\n"
    "已知情况与缺项\n已知：眼睛不适。缺项：是否戴隐形眼镜。"
)


class TestChatModel:
    """测试替身：不联网。系统提示词里带建议模板时按五段输出，否则回普通聊天。"""

    def stream_reply(self, messages, *, system, tools=(), on_text=None, middleware=()):
        text = ADVICE_TEXT if "给出建议" in system else "测试回复"
        if on_text:
            for start in range(0, len(text), 8):
                on_text(text[start:start + 8])
        return text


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


class LoginBoundaryTests(ApiTestCase):
    def test_business_endpoints_require_login(self):
        cases = (
            ("get", "/api/patient/sessions"),
            ("post", "/api/patient/sessions"),
            ("post", "/api/patient/sessions/missing/messages"),
            ("post", "/api/patient/sessions/missing/attachments"),
            ("post", "/api/patient/sessions/missing/reminders"),
            ("post", "/api/patient/sessions/missing/summary"),
            ("get", "/api/patient/personal"),
            ("get", "/api/care-nav/cities"),
        )
        for headers in ({}, {"X-Patient-Key": "retired"}, {"Authorization": "Bearer expired"}):
            for method, path in cases:
                with self.subTest(method=method, path=path, headers=list(headers)):
                    self.assertEqual(self.client.request(method, path, headers=headers).status_code, 401)
        headers = self.login_headers()
        self.assertEqual(self.client.get("/api/patient/sessions", headers=headers).json()["items"], [])
        self.assertEqual(self.client.post("/api/patient/sessions", headers=headers, json={}).status_code, 201)


class AccountEndpointTests(ApiTestCase):
    def test_history_requires_login(self) -> None:
        self.assertEqual(self.client.get("/api/patient/sessions").status_code, 401)
        self.assertEqual(self.client.get("/api/patient/export").status_code, 401)

    def test_logged_in_intake_appears_in_history(self) -> None:
        account = self.account()
        headers = {"Authorization": f"Bearer {account['token']}"}
        created = self.intake(headers, "眼睛有点痒")
        self.assertEqual(created.status_code, 200, created.text)
        history = self.client.get("/api/patient/sessions", headers=headers)
        self.assertEqual(len(history.json()["items"]), 1)

    def test_cross_account_read_is_404(self) -> None:
        owner = self.account("api-owner")
        other = self.account("api-other")
        headers = {"Authorization": f"Bearer {owner['token']}"}
        created = self.intake(headers, "眼睛干")
        response = self.client.get(
            f"/api/patient/sessions/{created['session']['session_id']}",
            headers={"Authorization": f"Bearer {other['token']}"},
        )
        self.assertEqual(response.status_code, 404)

    def test_delete_removes_session(self) -> None:
        account = self.account("api-delete")
        headers = {"Authorization": f"Bearer {account['token']}"}
        created = self.intake(headers, "眼睛干")
        session_id = created["session"]["session_id"]
        deleted = self.client.delete(
            f"/api/patient/sessions/{session_id}", headers=headers,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/patient/sessions/{session_id}", headers=headers).status_code,
            404,
        )


class SessionManagementTests(ApiTestCase):
    def test_account_rename_updates_history_and_keeps_saved_records(self) -> None:
        owner = self.account("rename-owner")
        other = self.account("rename-other")
        headers = {"Authorization": f"Bearer {owner['token']}"}
        created = self.intake(headers, "眼睛不适")
        self.assertEqual(created.status_code, 200, created.text)
        session_id = created.json()["session"]["session_id"]
        path = f"/api/patient/sessions/{session_id}"
        saved = self.summary(headers, session_id)
        self.assertEqual(saved.status_code, 200, saved.text)
        before = self.client.get(path, headers=headers).json()

        other_headers = {"Authorization": f"Bearer {other['token']}"}
        denied = self.client.patch(path, json={"title": "其他账号的标题"}, headers=other_headers)
        self.assertEqual((denied.status_code, denied.json()), (404, {"detail": "记录不存在"}))
        denied = self.client.delete(path, headers=other_headers)
        self.assertEqual((denied.status_code, denied.json()), (404, {"detail": "记录不存在"}))
        legacy = conversation_repository.create_conversation(owner["user"]["id"], "旧对话")
        denied = self.client.patch(f"/api/patient/sessions/{legacy['id']}", headers=headers,
                                   json={"title": "改旧对话"})
        self.assertEqual((denied.status_code, denied.json()), (404, {"detail": "记录不存在"}))

        response = self.client.patch(path, headers=headers, json={"title": "  复查前的问询  "})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"session_id": session_id, "title": "复查前的问询"})
        before["session"]["title"] = "复查前的问询"
        self.assertEqual(self.client.get(path, headers=headers).json(), before)
        history = self.client.get("/api/patient/sessions", headers=headers).json()
        self.assertEqual(history["items"], [before["session"]])

    def test_rename_requires_login_and_a_valid_title(self) -> None:
        headers = self.login_headers()
        created = self.client.post("/api/patient/sessions", headers=headers, json={}).json()
        session_id = created["session"]["session_id"]
        path = f"/api/patient/sessions/{session_id}"

        for credentials in ({}, {"X-Patient-Key": "another-guest-key"}):
            denied = self.client.patch(path, json={"title": "复查"}, headers=credentials)
            self.assertEqual((denied.status_code, denied.json()), (401, {"detail": "未登录"}))
            denied = self.client.delete(path, headers=credentials)
            self.assertEqual((denied.status_code, denied.json()), (401, {"detail": "未登录"}))
        for body in ({}, {"title": "　 "}, {"title": 123}, {"title": "眼" * 61}):
            invalid = self.client.patch(path, json=body, headers=headers)
            self.assertEqual(invalid.status_code, 422, invalid.text)

        title = "眼" * 60
        renamed = self.client.patch(path, json={"title": f" {title} "}, headers=headers)
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(renamed.json(), {"session_id": session_id, "title": title})
        self.assertEqual(self.client.delete(path, headers=headers).json(), {"ok": True})
        self.assertEqual(self.client.get("/api/patient/sessions", headers=headers).json()["items"], [])
        missing = self.client.patch(path, json={"title": "复查"}, headers=headers)
        self.assertEqual((missing.status_code, missing.json()), (404, {"detail": "记录不存在"}))


class RetiredEndpointTests(ApiTestCase):
    """旧入口必须真的不存在：留着一条旁路就绕过了患者安全规则。"""

    CASES = (
        ("get", "/api/chat/conversations"),
        ("post", "/api/chat/conversations"),
        ("post", "/api/chat/conversations/x/messages"),
        ("patch", "/api/chat/conversations/x/mode"),
        ("get", "/api/report-jobs"),
        ("post", "/api/report-jobs"),
        ("post", "/api/generate-report/"),
        ("get", "/api/reports"),
        ("get", "/api/screening/cases"),
        ("post", "/api/patient/sessions/obsolete/materials"),
        ("put", "/api/account/llm"),
        ("get", "/api/account/llm-presets"),
    )

    def test_old_routes_are_gone(self) -> None:
        for method, url in self.CASES:
            with self.subTest(url=url):
                response = getattr(self.client, method)(url)
                # 410 明确表示"已下线"，不会被当成临时故障去重试。
                self.assertEqual(response.status_code, 410, f"{method} {url}")
                self.assertIn("已下线", response.json()["detail"])


class AccountSurfaceTests(ApiTestCase):
    def test_me_reports_platform_model_state(self) -> None:
        account = self.account("api-me")
        response = self.client.get(
            "/api/account/me", headers={"Authorization": f"Bearer {account['token']}"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIn("model_configured", body)
        self.assertNotIn("llm", body)

    def test_usage_counts_care_sessions(self) -> None:
        account = self.account("api-usage")
        headers = {"Authorization": f"Bearer {account['token']}"}
        self.intake(headers, "眼睛干")
        response = self.client.get("/api/account/usage", headers=headers)
        self.assertEqual(response.json()["care_sessions"], 1)


class PinAndArchiveTests(ApiTestCase):
    """置顶、归档与账号权限。"""

    def _account_session(self, username: str, text: str = "眼睛有点干") -> tuple[dict, str]:
        account = self.account(username)
        headers = {"Authorization": f"Bearer {account['token']}"}
        created = self.intake(headers, "眼睛不适")
        self.assertEqual(created.status_code, 200, created.text)
        return headers, created.json()["session"]["session_id"]

    def test_pin_orders_history_and_repeat_keeps_timestamp(self) -> None:
        headers, first = self._account_session("pin-owner", "第一位问询")
        created = self.intake(headers, "第二位问询")
        second = created.json()["session"]["session_id"]
        base = self.client.get("/api/patient/sessions", headers=headers).json()
        self.assertEqual(set(item["session_id"] for item in base["items"]), {first, second})
        self.assertTrue(all("pinned_at" in item and "archived_at" in item for item in base["items"]))

        pinned = self.client.patch(
            f"/api/patient/sessions/{first}/pin", json={"pinned": True}, headers=headers,
        )
        self.assertEqual(pinned.status_code, 200, pinned.text)
        stamp = pinned.json()["pinned_at"]
        self.assertIsInstance(stamp, str)
        history = self.client.get("/api/patient/sessions", headers=headers).json()
        self.assertEqual(history["items"][0]["session_id"], first)
        self.assertEqual(history["items"][0]["pinned_at"], stamp)

        repeated = self.client.patch(
            f"/api/patient/sessions/{first}/pin", json={"pinned": True}, headers=headers,
        )
        self.assertEqual(repeated.json()["pinned_at"], stamp)

        self.client.patch(
            f"/api/patient/sessions/{second}/pin", json={"pinned": True}, headers=headers,
        )
        history = self.client.get("/api/patient/sessions", headers=headers).json()
        self.assertEqual(history["items"][0]["session_id"], second)

        unpinned = self.client.patch(
            f"/api/patient/sessions/{first}/pin", json={"pinned": False}, headers=headers,
        )
        self.assertIsNone(unpinned.json()["pinned_at"])

    def test_archive_moves_lists_and_restore_keeps_updated_at(self) -> None:
        headers, first = self._account_session("archive-owner", "要归档的问询")
        self.intake(headers, "留在架上的问询")
        before = self.client.get(f"/api/patient/sessions/{first}", headers=headers).json()["session"]
        original_updated = before["updated_at"]

        archived = self.client.patch(
            f"/api/patient/sessions/{first}/archive", json={"archived": True}, headers=headers,
        )
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertIsInstance(archived.json()["archived_at"], str)

        active = self.client.get("/api/patient/sessions", headers=headers).json()
        self.assertNotIn(first, [item["session_id"] for item in active["items"]])
        saved = self.client.get("/api/patient/sessions?archived=true", headers=headers).json()
        self.assertEqual([item["session_id"] for item in saved["items"]], [first])
        # 归档对话仍可查看，updated_at 未被归档动作改写。
        detail = self.client.get(f"/api/patient/sessions/{first}", headers=headers)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["session"]["updated_at"], original_updated)

        restored = self.client.patch(
            f"/api/patient/sessions/{first}/archive", json={"archived": False}, headers=headers,
        )
        self.assertIsNone(restored.json()["archived_at"])
        self.assertEqual(
            self.client.get(f"/api/patient/sessions/{first}", headers=headers).json()["session"]["updated_at"],
            original_updated,
        )
        self.assertIn(first, [item["session_id"] for item in
                              self.client.get("/api/patient/sessions", headers=headers).json()["items"]])

    def test_archive_clears_pin_and_blocks_pin_until_restored(self) -> None:
        headers, session_id = self._account_session("archive-pin-owner")
        self.client.patch(
            f"/api/patient/sessions/{session_id}/pin", json={"pinned": True}, headers=headers,
        )
        archived = self.client.patch(
            f"/api/patient/sessions/{session_id}/archive", json={"archived": True}, headers=headers,
        ).json()
        self.assertIsNone(archived["pinned_at"])
        denied = self.client.patch(
            f"/api/patient/sessions/{session_id}/pin", json={"pinned": True}, headers=headers,
        )
        self.assertEqual((denied.status_code, denied.json()), (409, {"detail": "请先恢复归档对话"}))
        self.client.patch(
            f"/api/patient/sessions/{session_id}/archive", json={"archived": False}, headers=headers,
        )
        again = self.client.patch(
            f"/api/patient/sessions/{session_id}/pin", json={"pinned": True}, headers=headers,
        )
        self.assertIsInstance(again.json()["pinned_at"], str)

    def test_object_endpoints_return_404_for_other_identities(self) -> None:
        _, session_id = self._account_session("object-owner")
        other = self.account("object-other")
        other_headers = {"Authorization": f"Bearer {other['token']}"}
        for suffix in ("pin", "archive"):
            path = f"/api/patient/sessions/{session_id}/{suffix}"
            body = {"pinned": True} if suffix == "pin" else {"archived": True}
            for credentials in ({}, other_headers, {"X-Patient-Key": "someone-else"}):
                denied = self.client.patch(path, json=body, headers=credentials)
                self.assertEqual(denied.status_code, 404 if credentials == other_headers else 401)

    def test_invalid_archived_query_is_rejected(self) -> None:
        headers, _ = self._account_session("query-owner")
        response = self.client.get("/api/patient/sessions?archived=maybe", headers=headers)
        self.assertEqual(response.status_code, 422)

    def test_archived_blocks_content_writes_but_not_view_export_delete(self) -> None:
        headers, session_id = self._account_session("write-owner")
        self.client.patch(
            f"/api/patient/sessions/{session_id}/archive", json={"archived": True}, headers=headers,
        )
        path = f"/api/patient/sessions/{session_id}"
        for method, suffix, body in (
            ("post", "/reminders", {"due_text": "一周后复查"}),
            ("post", "/messages", {"client_message_id": "abc123", "text": "还能问吗"}),
        ):
            with self.subTest(url=suffix):
                denied = getattr(self.client, method)(path + suffix, json=body, headers=headers)
                self.assertEqual((denied.status_code, denied.json()), (409, {"detail": "请先恢复归档对话"}))
        self.assertEqual(self.client.get(path, headers=headers).status_code, 200)
        exported = self.client.get("/api/patient/export", headers=headers)
        self.assertEqual(exported.status_code, 200)
        self.assertIn(session_id, [item["session"]["session_id"] for item in exported.json()["sessions"]])

        self.assertEqual(self.client.delete(path, headers=headers).json(), {"ok": True})

    def test_export_and_usage_count_archived_sessions(self) -> None:
        headers, session_id = self._account_session("count-owner")
        self.client.patch(
            f"/api/patient/sessions/{session_id}/archive", json={"archived": True}, headers=headers,
        )
        exported = self.client.get("/api/patient/export", headers=headers).json()
        self.assertEqual(len(exported["sessions"]), 1)
        usage = self.client.get("/api/account/usage", headers=headers).json()
        self.assertEqual(usage["care_sessions"], 1)


if __name__ == "__main__":
    unittest.main()
