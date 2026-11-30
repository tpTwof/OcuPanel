"""聊天扩展 C 批回归：单会话导出、停止回复、附件引用。"""

from __future__ import annotations

import io
import unittest
from unittest.mock import patch

from PIL import Image

from test_chat_routes import ApiTestCase

from core import config, db
from modules.chat import agent as chat, repository as repo


def png_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, format="PNG")
    return buffer.getvalue()


class ChatExtensionsCTests(ApiTestCase):
    def setUp(self) -> None:
        super().setUp()
        # files 模块的表由 main.py 的 lifespan 建，直接 TestClient 不走 lifespan，这里补建。
        from modules.files import repository as files_repo

        with db.connect() as conn:
            files_repo.init_schema(conn)

    def _account_session(self, username: str, text: str = "右眼有点干") -> tuple[dict, str]:
        account = self.account(username)
        headers = {"Authorization": f"Bearer {account['token']}"}
        created = self.client.post("/api/patient/intake", json={"text": text}, headers=headers)
        self.assertEqual(created.status_code, 200, created.text)
        return headers, created.json()["session"]["session_id"]

    def _guest_session(self, key: str | None = None) -> tuple[dict, str]:
        created = self.client.post("/api/patient/sessions", json={"guest_key": key})
        self.assertEqual(created.status_code, 201, created.text)
        data = created.json()
        return {"X-Patient-Key": data["guest_key"]}, data["session"]["session_id"]

    def _send(self, sid: str, headers: dict, mid: str, **payload) -> object:
        return self.client.post(
            f"/api/patient/sessions/{sid}/messages", headers=headers,
            json={"client_message_id": mid, **payload},
        )

    def _upload(self, sid: str, headers: dict) -> str:
        response = self.client.post(
            "/api/files/attachments", headers=headers, data={"session_id": sid},
            files={"file": ("note.png", png_bytes(), "image/png")},
        )
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["attachment_id"]

    def _confirm(self, attachment_id: str, headers: dict) -> None:
        response = self.client.post(
            f"/api/files/attachments/{attachment_id}/confirm", headers=headers,
            json={"lines": [{"page": 1, "line": 1, "confirmed_text": "携带原检查单"}]},
        )
        self.assertEqual(response.status_code, 200, response.text)

    # ------------------------------------------------------------------
    # C1 单会话导出
    # ------------------------------------------------------------------
    def test_single_session_export_and_ownership(self) -> None:
        headers, sid = self._account_session("export-owner")
        self._send(sid, headers, "turn-1", text="右眼干涩")
        exported = self.client.get(f"/api/patient/sessions/{sid}/export", headers=headers)
        self.assertEqual(exported.status_code, 200, exported.text)
        body = exported.json()
        self.assertEqual(body["schema_version"], 1)
        self.assertTrue(body["ai_generated"])
        self.assertTrue(body["disclosure"])
        self.assertEqual(body["session"]["session"]["session_id"], sid)
        self.assertTrue(body["session"]["messages"])
        self.assertEqual(body["session"]["session"]["session_id"], sid)

        other = self.account("export-foreign")
        other_headers = {"Authorization": f"Bearer {other['token']}"}
        denied = self.client.get(f"/api/patient/sessions/{sid}/export", headers=other_headers)
        self.assertEqual((denied.status_code, denied.json()), (404, {"detail": "记录不存在"}))

    def test_guest_can_export_own_session_and_missing_key_is_404(self) -> None:
        headers, sid = self._guest_session()
        self._send(sid, headers, "turn-1", text="右眼干涩")
        exported = self.client.get(f"/api/patient/sessions/{sid}/export", headers=headers)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(exported.json()["session"]["session"]["session_id"], sid)
        self.assertEqual(self.client.get(f"/api/patient/sessions/{sid}/export").status_code, 404)

    def test_archived_session_is_still_exportable(self) -> None:
        headers, sid = self._account_session("export-archived")
        self._send(sid, headers, "turn-1", text="右眼干涩")
        archived = self.client.patch(
            f"/api/patient/sessions/{sid}/archive", headers=headers, json={"archived": True},
        )
        self.assertEqual(archived.status_code, 200, archived.text)
        exported = self.client.get(f"/api/patient/sessions/{sid}/export", headers=headers)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(exported.json()["session"]["session"]["session_id"], sid)

    # ------------------------------------------------------------------
    # C2 停止回复
    # ------------------------------------------------------------------
    def test_turn_state_machine_and_cascade_delete(self) -> None:
        session = repo.create_session(
            user_id=None, guest_key="turn-guest-key", conversation_id=None, title="turn",
        )
        sid = session["session_id"]
        cid = "turn-client-1"

        repo.start_turn(sid, cid)
        turn = repo.get_turn(sid, cid)
        self.assertEqual(turn["status"], "generating")
        self.assertFalse(turn["cancel_requested"])

        self.assertEqual(repo.request_cancel(sid, cid), "cancelling")
        turn = repo.get_turn(sid, cid)
        self.assertEqual(turn["status"], "cancelling")
        self.assertTrue(turn["cancel_requested"])

        self.assertTrue(repo.complete_turn(sid, cid))
        self.assertEqual(repo.get_turn(sid, cid)["status"], "cancelled")

        # 重试重置为 generating，且不再有取消标志。
        repo.start_turn(sid, cid)
        self.assertEqual(repo.get_turn(sid, cid)["status"], "generating")
        self.assertFalse(repo.complete_turn(sid, cid))
        self.assertEqual(repo.get_turn(sid, cid)["status"], "completed")

        repo.start_turn(sid, "turn-client-2")
        repo.fail_turn(sid, "turn-client-2")
        self.assertEqual(repo.get_turn(sid, "turn-client-2")["status"], "failed")

        # 删除会话后 care_turns 随外键级联清理。
        repo.delete_session(sid)
        self.assertIsNone(repo.get_turn(sid, cid))

    def test_cancel_endpoint_contract(self) -> None:
        headers, sid = self._guest_session()

        # 未知 client_message_id：无 turn、无消息。
        missing = self.client.post(
            f"/api/patient/sessions/{sid}/messages/never/cancel", headers=headers,
        )
        self.assertEqual((missing.status_code, missing.json()), (404, {"detail": "记录不存在"}))

        # 非模型消息同步完成：cancel 是幂等 no-op。
        done = self._send(sid, headers, "done-1", text="你好")
        self.assertEqual(done.status_code, 200)
        noop = self.client.post(
            f"/api/patient/sessions/{sid}/messages/done-1/cancel", headers=headers,
        )
        self.assertEqual(noop.status_code, 200)
        self.assertEqual(noop.json()["status"], "completed")
        self.assertFalse(noop.json()["cancelled"])

        # 在途模型调用（generating）：只落标志，诚实返回 503。
        repo.start_turn(sid, "inflight-1")
        inflight = self.client.post(
            f"/api/patient/sessions/{sid}/messages/inflight-1/cancel", headers=headers,
        )
        self.assertEqual((inflight.status_code, inflight.json()),
                         (503, {"detail": "无法确认模型调用已退出"}))
        self.assertEqual(repo.get_turn(sid, "inflight-1")["status"], "cancelling")

        # 越权一律 404。
        foreign_headers, _ = self._account_session("cancel-foreign")
        denied = self.client.post(
            f"/api/patient/sessions/{sid}/messages/inflight-1/cancel", headers=foreign_headers,
        )
        self.assertEqual(denied.status_code, 404)

        # 归档会话写操作 409。
        arch_headers, arch_sid = self._account_session("cancel-archived")
        self._send(arch_sid, arch_headers, "m-1", text="你好")
        self.assertEqual(
            self.client.patch(
                f"/api/patient/sessions/{arch_sid}/archive", headers=arch_headers,
                json={"archived": True},
            ).status_code, 200,
        )
        archived = self.client.post(
            f"/api/patient/sessions/{arch_sid}/messages/m-1/cancel", headers=arch_headers,
        )
        self.assertEqual((archived.status_code, archived.json()), (409, {"detail": "请先恢复归档对话"}))

    def test_late_model_result_is_discarded(self) -> None:
        headers, sid = self._guest_session()
        cid = "turn-late-1"

        def fake_decide(client, context, *, on_progress=None):
            # 模拟模型在途时用户点了停止：先落取消标志，再返回迟到的模型结果。
            repo.request_cancel(sid, cid)
            return chat.Reply(text="迟到的模型回复")

        with patch.object(config, "PLATFORM_LLM_API_KEY", "test-key"), \
                patch.object(chat, "decide_turn", side_effect=fake_decide):
            response = self._send(sid, headers, cid, text="右眼干涩")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["assistant_message"]["text"], "已停止生成回复。")
        self.assertEqual(body["assistant_message"]["status"], "cancelled")
        self.assertTrue(body["assistant_message"]["meta"]["cancelled"])
        self.assertNotIn("迟到的模型回复", body["assistant_message"]["text"])
        self.assertEqual(repo.get_turn(sid, cid)["status"], "cancelled")

    def test_emergency_is_not_affected_by_cancel(self) -> None:
        headers, sid = self._guest_session()
        response = self._send(sid, headers, "emergency-1", flags=["curtain"])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["card"]["level"], "emergency")
        # 急症不经过模型，也没有 turn 记录；cancel 是幂等 no-op。
        self.assertIsNone(repo.get_turn(sid, "emergency-1"))
        cancel = self.client.post(
            f"/api/patient/sessions/{sid}/messages/emergency-1/cancel", headers=headers,
        )
        self.assertEqual(cancel.status_code, 200, cancel.text)
        self.assertEqual(cancel.json()["status"], "completed")
        self.assertFalse(cancel.json()["cancelled"])

    # ------------------------------------------------------------------
    # C3 附件引用
    # ------------------------------------------------------------------
    def test_attachment_reference_requires_confirmed_and_owned(self) -> None:
        headers, sid = self._guest_session()

        # 未确认：422。
        unconfirmed = self._upload(sid, headers)
        denied = self._send(sid, headers, "att-1", text="右眼干涩",
                            attachment_ids=[unconfirmed])
        self.assertEqual((denied.status_code, denied.json()),
                         (422, {"detail": "附件尚未确认，无法引用"}))

        # 确认后引用成功，且落库回显。
        self._confirm(unconfirmed, headers)
        ok = self._send(sid, headers, "att-2", text="右眼干涩", attachment_ids=[unconfirmed])
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["user_message"]["meta"]["attachment_ids"], [unconfirmed])

        # 同一 client_message_id 换内容 → 409；原内容重试返回同一结果。
        conflict = self._send(sid, headers, "att-2", text="左眼也干", attachment_ids=[unconfirmed])
        self.assertEqual(conflict.status_code, 409)
        replay = self._send(sid, headers, "att-2", text="右眼干涩", attachment_ids=[unconfirmed])
        self.assertEqual(replay.status_code, 200, replay.text)

        # 他人附件：越权 404。
        other_headers, other_sid = self._guest_session(key="attachment-other-key")
        other_att = self._upload(other_sid, other_headers)
        self._confirm(other_att, other_headers)
        foreign = self._send(sid, headers, "att-3", text="右眼干涩", attachment_ids=[other_att])
        self.assertEqual((foreign.status_code, foreign.json()), (404, {"detail": "附件不存在"}))

    def test_attachment_count_is_capped_at_20(self) -> None:
        headers, sid = self._guest_session()
        too_many = self.client.post(
            f"/api/patient/sessions/{sid}/messages", headers=headers,
            json={"client_message_id": "att-too-many", "text": "你好",
                  "attachment_ids": [f"att-{index}" for index in range(21)]},
        )
        self.assertEqual(too_many.status_code, 422)


if __name__ == "__main__":
    unittest.main()
