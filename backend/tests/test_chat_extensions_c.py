"""聊天扩展 C 批回归：单会话导出、停止回复、附件引用。"""

from __future__ import annotations

import io
import json
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

from PIL import Image

from test_chat_routes import ApiTestCase

from core import config, db
from modules.chat import cancellation
from modules.chat import repository as repo
from modules.chat import service as chat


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
        created = self.intake(headers, text)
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

    def _send(self, sid: str, headers: dict, mid: str, **payload) -> object:
        """发一轮对话；2xx 返回 done 数据（旧 Response 形状），错误原样返回。"""
        response = self.client.post(
            f"/api/patient/sessions/{sid}/messages",
            headers={**headers, "Accept": "application/x-ndjson"},
            json={"client_message_id": mid, **payload},
        )
        if response.status_code != 200:
            return response
        events = [json.loads(line) for line in response.text.splitlines()]
        last = events[-1]
        if last["type"] == "cancelled":
            return _JsonResult({"detail": "回复已停止", "text": last["text"]}, status=409)
        if last["type"] != "done":
            return _JsonResult({"detail": last.get("detail")}, status=last.get("status", 500))
        return _JsonResult(last["data"])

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
        attachment_id = self._upload(sid, headers)
        self._send(sid, headers, "turn-1", text="右眼干涩")
        exported = self.client.get(f"/api/patient/sessions/{sid}/export", headers=headers)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(exported.headers["cache-control"], "no-store")
        self.assertEqual(exported.json()["session"]["attachments"][0]["attachment_id"], attachment_id)
        account_export = self.client.get("/api/patient/export", headers=headers)
        self.assertEqual(account_export.headers["cache-control"], "no-store")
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

    def test_owner_can_export_own_session_and_unauthenticated_is_401(self) -> None:
        headers, sid = self._owned_session()
        self._send(sid, headers, "turn-1", text="右眼干涩")
        exported = self.client.get(f"/api/patient/sessions/{sid}/export", headers=headers)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertEqual(exported.json()["session"]["session"]["session_id"], sid)
        self.assertEqual(self.client.get(f"/api/patient/sessions/{sid}/export").status_code, 401)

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
        headers, sid = self._owned_session()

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

        # 本进程没有运行线程的遗留 generating（如崩溃后）：直接收尾为 cancelled。
        repo.start_turn(sid, "inflight-1")
        repo.create_run(sid, "inflight-1", "chat", {"request": {"text": "模拟中断"}})
        inflight = self.client.post(
            f"/api/patient/sessions/{sid}/messages/inflight-1/cancel", headers=headers,
        )
        self.assertEqual(inflight.status_code, 200, inflight.text)
        self.assertEqual(inflight.json()["status"], "cancelled")
        self.assertEqual(repo.get_turn(sid, "inflight-1")["status"], "cancelled")
        pending = repo.pending_runs(sid)
        self.assertEqual(pending[0]["status"], "cancelled")
        self.assertTrue(pending[0]["stale"])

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

    def test_stop_mid_stream_then_resume_continues_from_partial(self) -> None:
        headers, sid = self._owned_session()
        cid = "turn-stop-1"
        seen: dict = {}

        class StoppedModel:
            def stream_reply(self, messages, *, system, tools=(), on_text=None, middleware=()):
                on_text("前半句，")
                cancellation.signal_cancel(sid, cid)  # 用户此刻点了停止
                on_text("不应出现的内容")
                return "不应返回"

        class ResumedModel:
            def stream_reply(self, messages, *, system, tools=(), on_text=None, middleware=()):
                seen["system"], seen["messages"] = system, messages
                on_text("后半句。")
                return "后半句。"

        with patch.object(chat, "platform_client", return_value=StoppedModel()):
            stopped = self._send(sid, headers, cid, text="右眼干涩")
        self.assertEqual((stopped.status_code, stopped.json()["text"]), (409, "前半句，"))
        self.assertEqual(repo.list_messages(sid), [])
        self.assertEqual(repo.get_turn(sid, cid)["status"], "cancelled")
        self.assertEqual(repo.get_run(sid, cid)["state"]["partial_text"], "前半句，")

        with patch.object(chat, "platform_client", return_value=ResumedModel()):
            resumed = self._send(sid, headers, cid, resume=True)
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(resumed.json()["assistant_message"]["text"], "前半句，后半句。")
        self.assertIn("continue_from", json.dumps(seen["messages"], ensure_ascii=False))
        self.assertIn("continue_from", seen["system"])
        self.assertEqual(repo.get_turn(sid, cid)["status"], "completed")

    def test_stop_before_tool_call_raises_at_checkpoint(self) -> None:
        from modules.chat.tool_guard import ToolGuardMiddleware, TurnPolicy

        policy = TurnPolicy(check_cancel=lambda: (_ for _ in ()).throw(cancellation.TurnCancelled()))
        guard = ToolGuardMiddleware(policy, ())
        with self.assertRaises(cancellation.TurnCancelled):
            guard.run("read", {}, "call-1", lambda args: None)

    def test_stop_during_provider_timeout_keeps_partial_reply(self) -> None:
        headers, sid = self._owned_session()
        cid = "stop-with-timeout"
        started, release = Event(), Event()
        replies = []

        class TimedOutModel:
            def stream_reply(self, messages, *, system, tools=(), on_text=None, middleware=()):
                on_text("已生成的内容。")
                started.set()
                if not release.wait(5):
                    raise RuntimeError("测试未及时发出停止请求")
                raise TimeoutError("上游响应超时")

        with patch.object(chat, "platform_client", return_value=TimedOutModel()):
            thread = Thread(target=lambda: replies.append(self._send(sid, headers, cid, text="测试问询")))
            thread.start()
            try:
                self.assertTrue(started.wait(5))
                cancel = self.client.post(f"/api/patient/sessions/{sid}/messages/{cid}/cancel", headers=headers)
                self.assertEqual(cancel.json()["status"], "cancelling")
            finally:
                release.set()
                thread.join(10)

        self.assertFalse(thread.is_alive())
        self.assertEqual((replies[0].status_code, replies[0].json().get("text")), (409, "已生成的内容。"))
        self.assertEqual(repo.get_run(sid, cid)["state"]["partial_text"], "已生成的内容。")
        self.assertEqual(repo.list_messages(sid), [])

    def test_failed_resume_remains_retryable_without_advancing_checkpoint(self) -> None:
        headers, sid = self._owned_session()
        cid = "resume-with-timeout"
        repo.start_turn(sid, cid)
        repo.force_cancel_turn(sid, cid)
        repo.create_run(sid, cid, "chat", {"request": {"text": "测试问询"}})
        repo.finish_run(sid, cid, "cancelled", {"partial_text": "原有断点。"})

        class TimedOutModel:
            def stream_reply(self, messages, *, system, tools=(), on_text=None, middleware=()):
                on_text("尚未完成的续写。")
                raise TimeoutError("上游响应超时")

        with patch.object(chat, "platform_client", return_value=TimedOutModel()):
            failed = self._send(sid, headers, cid, resume=True)

        self.assertEqual(failed.status_code, 503)
        run = repo.get_run(sid, cid)
        self.assertEqual(run["state"]["partial_text"], "原有断点。")
        self.assertEqual(repo.pending_runs(sid)[0]["client_message_id"], cid)
        self.assertEqual(repo.list_messages(sid), [])
        mismatch = self._send(sid, headers, cid, text="被替换的问询", resume=True)
        self.assertEqual(mismatch.status_code, 409)
        self.assertEqual(repo.get_run(sid, cid)["state"]["partial_text"], "原有断点。")

    def test_database_backup_restores_attachment_and_access_boundaries(self) -> None:
        headers, sid = self._owned_session()
        other = self.login_headers("backup-other")
        source = db.DB_PATH
        destination = source.with_name("restored.db")
        script = Path(__file__).resolve().parents[2] / "tools" / "backup_db.py"
        self.assertEqual(self.client.get("/healthz").json(), {"status": "ok"})

        # 保持读快照，再上传附件，验证备份也包含仍在 WAL 中的提交。
        with closing(sqlite3.connect(source)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM file_attachments").fetchone()
            attachment_id = self._upload(sid, headers)
            subprocess.run([sys.executable, str(script), str(source), str(destination)],
                           check=True, capture_output=True, timeout=10)

        detail = f"/api/patient/sessions/{sid}"
        content = f"/api/files/attachments/{attachment_id}/content"
        with patch.object(db, "DB_PATH", destination):
            self.assertEqual(self.client.get(detail, headers=headers).json()["attachments"][0]["attachment_id"],
                             attachment_id)
            self.assertEqual(self.client.get(content, headers=headers).content, png_bytes())
            self.assertEqual(self.client.get(detail, headers=other).status_code, 404)
            self.assertEqual(self.client.get(content, headers=other).status_code, 404)

    def test_late_model_result_is_discarded(self) -> None:
        headers, sid = self._owned_session()
        cid = "turn-late-1"

        class LateModel:
            def stream_reply(self, messages, *, system, tools=(), on_text=None, middleware=()):
                # 模拟模型在途时用户点了停止：先落取消标志，再返回迟到的模型结果。
                repo.request_cancel(sid, cid)
                return "迟到的模型回复"

        with patch.object(chat, "platform_client", return_value=LateModel()):
            response = self._send(sid, headers, cid, text="右眼干涩")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["text"], "迟到的模型回复")  # 已写出的内容留作续写断点
        self.assertEqual(repo.list_messages(sid), [])
        self.assertEqual(repo.get_turn(sid, cid)["status"], "cancelled")

    def test_finished_turn_cannot_be_cancelled(self) -> None:
        headers, sid = self._owned_session()
        response = self._send(sid, headers, "finished-1", text="右眼干涩")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(repo.get_turn(sid, "finished-1")["status"], "completed")
        cancel = self.client.post(
            f"/api/patient/sessions/{sid}/messages/finished-1/cancel", headers=headers,
        )
        self.assertEqual(cancel.status_code, 200, cancel.text)
        self.assertEqual(cancel.json()["status"], "completed")
        self.assertFalse(cancel.json()["cancelled"])

    # ------------------------------------------------------------------
    # C3 附件引用
    # ------------------------------------------------------------------
    def test_attachment_reference_requires_current_session_ownership(self) -> None:
        headers, sid = self._owned_session()

        # 当前会话的上传附件可直接引用。
        unconfirmed = self._upload(sid, headers)
        denied = self._send(sid, headers, "att-1", text="右眼干涩",
                            attachment_ids=[unconfirmed])
        self.assertEqual(denied.status_code, 200, denied.text)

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
        other_headers, other_sid = self._owned_session(key="attachment-other-key")
        other_att = self._upload(other_sid, other_headers)
        self._confirm(other_att, other_headers)
        foreign = self._send(sid, headers, "att-3", text="右眼干涩", attachment_ids=[other_att])
        self.assertEqual((foreign.status_code, foreign.json()), (404, {"detail": "附件不存在"}))

    def test_attachment_count_is_capped_at_20(self) -> None:
        headers, sid = self._owned_session()
        too_many = self.client.post(
            f"/api/patient/sessions/{sid}/messages", headers=headers,
            json={"client_message_id": "att-too-many", "text": "你好",
                  "attachment_ids": [f"att-{index}" for index in range(21)]},
        )
        self.assertEqual(too_many.status_code, 422)


if __name__ == "__main__":
    unittest.main()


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
