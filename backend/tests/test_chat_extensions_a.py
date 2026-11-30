"""聊天扩展 A 批回归：检索、标签、消息分页、收藏与反馈。"""

from __future__ import annotations

import json
import unittest
from datetime import datetime

from test_chat_routes import ApiTestCase, _JsonResult

from modules.chat import repository as repo
from core import db


class ChatExtensionsATests(ApiTestCase):
    def _account_session(self, username: str, text: str = "眼睛有点干") -> tuple[dict, str]:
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
        if last["type"] != "done":
            return _JsonResult({"detail": last.get("detail")}, status=last.get("status", 500))
        return _JsonResult(last["data"])

    def test_search_requires_credentials_and_filters_title_scope_and_date(self) -> None:
        headers, first = self._account_session("search-owner", "周末问询眼睛干")
        second = self.intake(headers, "复查前准备")["session_id"]
        base = "/api/patient/sessions/search"
        guest_search = self.client.post(base, json={}, headers={"X-Patient-Key": "k" * 20})
        self.assertEqual(guest_search.status_code, 401)

        matched = self.client.post(base, headers=headers, json={"query": "复查"})
        self.assertEqual(matched.status_code, 200, matched.text)
        self.assertEqual([item["session_id"] for item in matched.json()["items"]], [second])
        self.assertIsNone(matched.json()["next_cursor"])

        self.assertEqual(self.client.post(base, headers=headers, json={"query": "复查", "scope": "archived"}
                                          ).json()["items"], [])
        self.client.patch(
            f"/api/patient/sessions/{second}/archive", json={"archived": True}, headers=headers,
        )
        archived = self.client.post(base, headers=headers,
                                    json={"query": "复查", "scope": "archived"}).json()
        self.assertEqual([item["session_id"] for item in archived["items"]], [second])
        self.assertTrue(archived["items"][0]["archived_at"])
        self.assertEqual(self.client.post(base, headers=headers,
                                          json={"query": "复查", "scope": "all"}).json()["items"][0]["session_id"], second)

        stamp = self.client.get(f"/api/patient/sessions/{second}", headers=headers).json()["session"]["updated_at"]
        point = datetime.fromisoformat(stamp).timestamp()
        after = self.client.post(base, headers=headers,
                                 json={"from": datetime.fromtimestamp(point + 10).isoformat()})
        self.assertEqual(after.json()["items"], [])
        before = self.client.post(base, headers=headers,
                                  json={"until": datetime.fromtimestamp(point - 10).isoformat()})
        self.assertEqual(before.json()["items"], [])
        self.assertEqual(self.client.post(base, headers=headers, json={"field": "body", "query": "x" * 101}
                                          ).status_code, 422)
        self.assertEqual(self.client.post(base, headers=headers, json={"scope": "everything"}
                                          ).status_code, 422)

    def test_search_body_snippet_tags_and_pinned(self) -> None:
        headers, sid = self._account_session("search-body", "周末问询")
        self._send(sid, headers, "body-1", text="想整理复查资料，带上去年的检查单")
        self.assertEqual(self.client.put(
            f"/api/patient/sessions/{sid}/tags", headers=headers,
            json={"tags": ["复查准备", "读检查单"]},
        ).status_code, 200)
        self.client.patch(f"/api/patient/sessions/{sid}/pin", json={"pinned": True}, headers=headers)

        body = self.client.post("/api/patient/sessions/search", headers=headers,
                                json={"query": "复查", "field": "body"})
        self.assertEqual(body.status_code, 200, body.text)
        item = body.json()["items"][0]
        self.assertEqual(item["session_id"], sid)
        self.assertIn("复查", item["snippet"])
        self.assertLessEqual(len(item["snippet"]), 120)
        self.assertEqual(item["tags"], ["复查准备", "读检查单"])

        tagged = self.client.post("/api/patient/sessions/search", headers=headers, json={"tag": "复查准备"})
        self.assertEqual([item["session_id"] for item in tagged.json()["items"]], [sid])
        self.assertEqual(self.client.post("/api/patient/sessions/search", headers=headers,
                                          json={"tag": "无此标签"}).json()["items"], [])
        pinned = self.client.post("/api/patient/sessions/search", headers=headers, json={"pinned": True})
        self.assertEqual([item["session_id"] for item in pinned.json()["items"]], [sid])
        self.assertEqual(self.client.post("/api/patient/sessions/search", headers=headers,
                                          json={"pinned": False}).json()["items"], [])

    def test_search_cursor_binds_identity_and_conditions(self) -> None:
        owner = self.account("cursor-owner")
        headers = {"Authorization": f"Bearer {owner['token']}"}
        for index in range(3):
            self.intake(headers, f"检索游标问询 {index}")
        base = "/api/patient/sessions/search"
        first = self.client.post(base, headers=headers, json={"query": "检索游标", "limit": 1}).json()
        self.assertIsNotNone(first["next_cursor"])
        second = self.client.post(base, headers=headers,
                                  json={"query": "检索游标", "limit": 1, "cursor": first["next_cursor"]}).json()
        self.assertNotEqual(first["items"][0]["session_id"], second["items"][0]["session_id"])
        self.assertIsNotNone(second["next_cursor"])

        other = self.account("cursor-other")
        other_headers = {"Authorization": f"Bearer {other['token']}"}
        cursor = first["next_cursor"]
        cases = (
            (other_headers, {"query": "检索游标", "limit": 1, "cursor": cursor}),
            (headers, {"query": "别的关键词", "limit": 1, "cursor": cursor}),
            (headers, {"query": "检索游标", "limit": 2, "cursor": cursor}),
            (headers, {"query": "检索游标", "limit": 1, "cursor": cursor[:-2] + "xx"}),
        )
        for auth_headers, body in cases:
            with self.subTest(body=body):
                response = self.client.post(base, headers=auth_headers, json=body)
                self.assertEqual(response.status_code, 422, response.text)

    def test_tags_are_idempotent_scoped_echoed_and_archived_writes_409(self) -> None:
        headers, sid = self._account_session("tags-owner")
        other = self.account("tags-other")
        other_headers = {"Authorization": f"Bearer {other['token']}"}
        path = f"/api/patient/sessions/{sid}/tags"
        body = {"tags": [" 复查准备 ", "读检查单", "复查准备"]}
        for credentials in ({}, other_headers, {"X-Patient-Key": "wrong-key"}):
            denied = self.client.put(path, headers=credentials, json=body)
            self.assertEqual(denied.status_code, 404 if credentials == other_headers else 401)

        before = self.client.get(f"/api/patient/sessions/{sid}", headers=headers).json()["session"]["updated_at"]
        saved = self.client.put(path, headers=headers, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json(), {"session_id": sid, "tags": ["复查准备", "读检查单"]})
        self.assertEqual(self.client.put(path, headers=headers, json=body).json(), saved.json())
        detail = self.client.get(f"/api/patient/sessions/{sid}", headers=headers).json()
        self.assertEqual(detail["session"]["tags"], ["复查准备", "读检查单"])
        self.assertEqual(detail["session"]["updated_at"], before)
        history = self.client.get("/api/patient/sessions", headers=headers).json()
        self.assertEqual(history["items"][0]["tags"], ["复查准备", "读检查单"])
        for invalid in ({"tags": ["x" * 21]}, {"tags": [f"t{i}" for i in range(11)]},
                        {"tags": ["   "]}, {"tags": "复查"}):
            self.assertEqual(self.client.put(path, headers=headers, json=invalid).status_code, 422)
        self.assertEqual(self.client.put(path, headers=headers, json={"tags": []}).json()["tags"], [])

        self.client.patch(f"/api/patient/sessions/{sid}/archive", json={"archived": True}, headers=headers)
        denied = self.client.put(path, headers=headers, json={"tags": ["仍可写"]})
        self.assertEqual((denied.status_code, denied.json()), (409, {"detail": "请先恢复归档对话"}))
        self.assertEqual(self.client.get(f"/api/patient/sessions/{sid}", headers=headers).status_code, 200)

    def test_tag_rows_cascade_on_delete(self) -> None:
        owner, sid = self._owned_session()
        self.client.put(f"/api/patient/sessions/{sid}/tags", headers=owner, json={"tags": ["复查"]})
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM care_session_tags WHERE session_id = ?",
                                          (sid,)).fetchone()[0], 1)
        repo.delete_session(sid)
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM care_session_tags WHERE session_id = ?",
                                          (sid,)).fetchone()[0], 0)

    def test_message_pagination_keeps_legacy_full_response_and_guards_cursors(self) -> None:
        key = "pagination-guest-key-1234"
        headers, sid = self._owned_session(key=key)
        other_headers, other_sid = self._owned_session(key=key)
        for index in range(5):
            response = self._send(sid, headers, f"turn-{index}", text=f"第 {index} 轮右眼干涩")
            self.assertEqual(response.status_code, 200, response.text)

        path = f"/api/patient/sessions/{sid}/messages"
        full = self.client.get(path, headers=headers).json()
        self.assertEqual(len(full["items"]), 10)
        self.assertNotIn("next_cursor", full)
        self.assertTrue(all(item["ai_generated"] == (item["role"] == "assistant") for item in full["items"]))

        seen: list[str] = []
        cursor = None
        pages = 0
        while True:
            params = {"limit": 3}
            if cursor:
                params["cursor"] = cursor
            page = self.client.get(path, headers=headers, params=params)
            self.assertEqual(page.status_code, 200, page.text)
            body = page.json()
            seen.extend(item["id"] for item in body["items"])
            self.assertEqual([item["sequence"] for item in body["items"]],
                             sorted(item["sequence"] for item in body["items"]))
            cursor = body["next_cursor"]
            pages += 1
            if not cursor:
                break
            self.assertLessEqual(pages, 5)
        self.assertEqual(len(seen), 10)
        self.assertEqual(len(set(seen)), 10)

        first = self.client.get(path, headers=headers, params={"limit": 3}).json()
        cases = (
            (headers, other_sid, first["next_cursor"], 422),
            ({"X-Patient-Key": "wrong-key"}, sid, first["next_cursor"], 401),
            (headers, sid, first["next_cursor"][:-2] + "zz", 422),
            (headers, sid, "not-a-cursor", 422),
        )
        for auth_headers, target, bad_cursor, expected in cases:
            with self.subTest(target=target):
                self.assertEqual(self.client.get(
                    f"/api/patient/sessions/{target}/messages", headers=auth_headers,
                    params={"limit": 3, "cursor": bad_cursor},
                ).status_code, expected)
        self.assertEqual(self.client.get(path, headers=headers, params={"limit": 0}).status_code, 422)
        self.assertEqual(self.client.get(path, headers=headers, params={"limit": 101}).status_code, 422)

    def test_bookmark_and_feedback_are_idempotent_and_scoped(self) -> None:
        headers, sid = self._account_session("bookmark-owner")
        other = self.account("bookmark-other")
        other_headers = {"Authorization": f"Bearer {other['token']}"}
        turn = self._send(sid, headers, "turn-1", text="右眼有点干").json()
        user_id = turn["user_message"]["id"]
        assistant_id = turn["assistant_message"]["id"]
        bookmark_path = f"/api/patient/sessions/{sid}/messages/{user_id}/bookmark"
        feedback_path = f"/api/patient/sessions/{sid}/messages/{assistant_id}/feedback"

        for credentials in ({}, other_headers):
            self.assertEqual(self.client.put(bookmark_path, headers=credentials,
                                             json={"bookmarked": True}).status_code, 404 if credentials else 401)
        self.assertEqual(self.client.put(f"/api/patient/sessions/{sid}/messages/missing/bookmark",
                                         headers=headers, json={"bookmarked": True}).status_code, 404)
        self.assertEqual(self.client.put(bookmark_path, headers=headers, json={}).status_code, 422)
        self.assertEqual(self.client.put(bookmark_path, headers=headers,
                                         json={"bookmarked": "yes"}).status_code, 422)

        saved = self.client.put(bookmark_path, headers=headers, json={"bookmarked": True})
        self.assertEqual(saved.json(), {"message_id": user_id, "bookmarked": True})
        self.assertEqual(self.client.put(bookmark_path, headers=headers,
                                         json={"bookmarked": True}).json(), saved.json())
        listed = self.client.get(f"/api/patient/sessions/{sid}/bookmarks", headers=headers).json()
        self.assertEqual([item["id"] for item in listed["items"]], [user_id])
        self.assertTrue(listed["items"][0]["bookmarked"])
        messages = self.client.get(f"/api/patient/sessions/{sid}/messages", headers=headers).json()["items"]
        self.assertTrue(next(item for item in messages if item["id"] == user_id)["bookmarked"])

        feedback = self.client.put(feedback_path, headers=headers, json={"category": "unclear"})
        self.assertEqual(feedback.json(), {"message_id": assistant_id, "category": "unclear"})
        self.assertEqual(self.client.put(feedback_path, headers=headers,
                                         json={"category": "unclear"}).json(), feedback.json())
        messages = self.client.get(f"/api/patient/sessions/{sid}/messages", headers=headers).json()["items"]
        self.assertEqual(next(item for item in messages if item["id"] == assistant_id)["feedback_category"], "unclear")
        revoked = self.client.put(feedback_path, headers=headers, json={"category": None})
        self.assertIsNone(revoked.json()["category"])
        self.assertEqual(self.client.put(f"/api/patient/sessions/{sid}/messages/{user_id}/feedback",
                                         headers=headers, json={"category": "helpful"}).status_code, 422)
        self.assertEqual(self.client.put(feedback_path, headers=headers,
                                         json={"category": "bad"}).status_code, 422)
        self.assertEqual(self.client.put(feedback_path, headers=other_headers,
                                         json={"category": "helpful"}).status_code, 404)

        self.client.put(bookmark_path, headers=headers, json={"bookmarked": False})
        self.assertEqual(self.client.get(f"/api/patient/sessions/{sid}/bookmarks",
                                         headers=headers).json()["items"], [])
        self.client.patch(f"/api/patient/sessions/{sid}/archive", json={"archived": True}, headers=headers)
        self.assertEqual(self.client.put(bookmark_path, headers=headers,
                                         json={"bookmarked": True}).status_code, 409)
        self.assertEqual(self.client.put(feedback_path, headers=headers,
                                         json={"category": "helpful"}).status_code, 409)
        self.assertEqual(self.client.get(f"/api/patient/sessions/{sid}/bookmarks",
                                         headers=headers).status_code, 200)
        self.assertEqual(self.client.get(f"/api/patient/sessions/{sid}/messages", headers=headers,
                                         params={"limit": 2}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
