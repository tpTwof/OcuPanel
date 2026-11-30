"""聊天扩展 B 批回归：引用、更正、幂等与 AI 标识。"""

from __future__ import annotations

import json
import unittest

from test_chat_routes import ApiTestCase, ALL_NO

from modules.chat import repository as repo
from modules.chat.chat_rules import repository as rule_repository


class ChatExtensionsBTests(ApiTestCase):
    def _account_session(self, username: str, text: str = "右眼有点干") -> tuple[dict, str]:
        account = self.account(username)
        headers = {"Authorization": f"Bearer {account['token']}"}
        created = self.client.post("/api/patient/intake", json={"text": text}, headers=headers)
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
        return self.client.post(
            f"/api/patient/sessions/{sid}/messages", headers=headers,
            json={"client_message_id": mid, **payload},
        )

    def test_quote_and_corrects_round_trip_with_ai_marker(self) -> None:
        headers, sid = self._owned_session()
        first = self._send(sid, headers, "turn-1", text="右眼干涩").json()
        user_id = first["user_message"]["id"]
        assistant_id = first["assistant_message"]["id"]
        self.assertTrue(first["assistant_message"]["ai_generated"])
        self.assertFalse(first["user_message"]["ai_generated"])

        quoted = self._send(sid, headers, "turn-2", text="报告里的眼压是什么意思？",
                            quote_message_id=assistant_id)
        self.assertEqual(quoted.status_code, 200, quoted.text)
        user = quoted.json()["user_message"]
        self.assertEqual(user["quote_message_id"], assistant_id)
        self.assertIsNone(user["corrects_message_id"])

        corrected = self._send(sid, headers, "turn-3", text="刚才写错了，是左眼",
                               corrects_message_id=user_id)
        self.assertEqual(corrected.status_code, 200, corrected.text)
        user = corrected.json()["user_message"]
        self.assertEqual(user["corrects_message_id"], user_id)
        self.assertIsNone(user["quote_message_id"])

        items = self.client.get(f"/api/patient/sessions/{sid}/messages", headers=headers).json()["items"]
        self.assertEqual(next(item for item in items if item["id"] == assistant_id)["ai_generated"], True)
        self.assertEqual(next(item for item in items if item["id"] == user_id)["quote_message_id"], None)
        self.assertEqual([item["corrects_message_id"] for item in items].count(user_id), 1)

    def test_reference_targets_are_validated_after_ownership(self) -> None:
        headers, sid = self._owned_session()
        first = self._send(sid, headers, "turn-1", text="右眼干涩").json()
        user_id = first["user_message"]["id"]
        assistant_id = first["assistant_message"]["id"]

        for payload in (
            {"quote_message_id": assistant_id, "corrects_message_id": user_id},
            {"quote_message_id": assistant_id, "reply_to": assistant_id},
            {"corrects_message_id": user_id, "reply_to": assistant_id},
            {"corrects_message_id": assistant_id, "text": "改成左眼"},
            {"corrects_message_id": user_id},
            {"quote_message_id": "missing-message", "text": "你好"},
        ):
            with self.subTest(payload=payload):
                response = self._send(sid, headers, f"bad-{len(payload)}", **payload)
                self.assertEqual(response.status_code, 422 if "missing" not in str(payload) else 404,
                                 response.text)
        self.assertEqual(len(repo.list_messages(sid)), 2)

        other = self.account("reference-other")
        other_headers = {"Authorization": f"Bearer {other['token']}"}
        denied = self._send(sid, other_headers, "foreign", text="你好", quote_message_id=assistant_id)
        self.assertEqual((denied.status_code, denied.json()), (404, {"detail": "记录不存在"}))

    def test_cross_session_reference_is_404_and_writes_nothing(self) -> None:
        key = "reference-guest-key-1234"
        headers, first_sid = self._owned_session(key=key)
        headers_b, second_sid = self._owned_session(key=key)
        turn = self._send(first_sid, headers, "turn-1", text="右眼干涩").json()
        user_id = turn["user_message"]["id"]
        assistant_id = turn["assistant_message"]["id"]

        for field, target in (("quote_message_id", assistant_id), ("corrects_message_id", user_id)):
            with self.subTest(field=field):
                denied = self._send(second_sid, headers_b, f"{field}-bad", text="左眼也干", **{field: target})
                self.assertEqual((denied.status_code, denied.json()), (404, {"detail": "记录不存在"}))
        self.assertEqual(repo.list_messages(second_sid), [])
        self.assertEqual(rule_repository.list_facts(second_sid), [])

    def test_fingerprint_includes_reference_targets(self) -> None:
        headers, sid = self._owned_session()
        first = self._send(sid, headers, "turn-1", text="右眼干涩").json()
        user_id = first["user_message"]["id"]
        assistant_id = first["assistant_message"]["id"]
        second_user = self._send(sid, headers, "turn-2", text="没有").json()["user_message"]["id"]

        quoted = self._send(sid, headers, "quote-turn", text="你好", quote_message_id=assistant_id)
        self.assertEqual(quoted.status_code, 200, quoted.text)
        self.assertEqual(self._send(sid, headers, "quote-turn", text="你好",
                                    quote_message_id=assistant_id).json(), quoted.json())
        conflict = self._send(sid, headers, "quote-turn", text="你好", quote_message_id=user_id)
        self.assertEqual(conflict.status_code, 409)

        corrected = self._send(sid, headers, "correct-turn", text="刚才写错了，是左眼",
                               corrects_message_id=user_id)
        self.assertEqual(corrected.status_code, 200, corrected.text)
        self.assertEqual(self._send(sid, headers, "correct-turn", text="刚才写错了，是左眼",
                                    corrects_message_id=second_user).status_code, 409)
        self.assertEqual(self._send(sid, headers, "correct-turn", text="换了文字",
                                    corrects_message_id=user_id).status_code, 409)

    def test_correction_keeps_original_message_decision_and_only_raises_level(self) -> None:
        headers, sid = self._account_session("correction-owner")
        first = self._send(sid, headers, "turn-1", text="右眼有点干", answers=ALL_NO,
                           finish_assessment=True).json()
        self.assertEqual(first["card"]["level"], "self_care")
        original_user = first["user_message"]["id"]
        original_decision = first["decision"]["decision_id"]

        correction = self._send(sid, headers, "turn-2", text="右眼突然看不见了",
                                corrects_message_id=original_user)
        self.assertEqual(correction.status_code, 200, correction.text)
        self.assertEqual(correction.json()["card"]["level"], "emergency")
        self.assertEqual(correction.json()["user_message"]["corrects_message_id"], original_user)

        original = repo.get_message(sid, original_user)
        self.assertTrue(original["text"].startswith("右眼有点干"))
        self.assertEqual(original["corrects_message_id"], None)
        # intake 自带一条 undetermined 决定；原始问询的 self_care 决定必须原样保留。
        decisions = rule_repository.list_decisions(sid)
        self.assertEqual([item["level"] for item in decisions], ["undetermined", "self_care", "emergency"])
        self.assertEqual(decisions[-2]["decision_id"], original_decision)
        cards = rule_repository.list_cards(sid)
        self.assertEqual([item["level"] for item in cards], ["undetermined", "self_care", "emergency"])
        self.assertEqual(cards[-2]["decision_id"], original_decision)

        downgrade = self._send(sid, headers, "turn-3", text="其实是我自己看屏幕久了干涩",
                               answers=ALL_NO, corrects_message_id=original_user)
        self.assertEqual(downgrade.status_code, 200, downgrade.text)
        self.assertEqual(downgrade.json()["card"]["level"], "emergency")
        self.assertEqual([item["level"] for item in rule_repository.list_decisions(sid)],
                         ["undetermined", "self_care", "emergency", "emergency"])
        self.assertEqual(rule_repository.previous_referral(sid)["level"], "emergency")

    def test_ai_marker_and_references_survive_stream_and_export(self) -> None:
        headers, sid = self._account_session("export-owner")
        first = self._send(sid, headers, "turn-1", text="右眼干涩").json()
        assistant_id = first["assistant_message"]["id"]
        body = {"client_message_id": "turn-2", "text": "报告里的 OCT 是什么意思？",
                "quote_message_id": assistant_id}
        path = f"/api/patient/sessions/{sid}/messages"
        with self.client.stream("POST", path, headers={**headers, "Accept": "application/x-ndjson"},
                                json=body) as response:
            self.assertEqual(response.status_code, 200)
            events = [json.loads(line) for line in response.iter_lines()]
        self.assertEqual(events[-1]["type"], "done")
        result = events[-1]["data"]
        self.assertTrue(result["assistant_message"]["ai_generated"])
        self.assertEqual(result["user_message"]["quote_message_id"], assistant_id)
        self.assertEqual(result, self.client.post(path, headers=headers, json=body).json())

        exported = self.client.get("/api/patient/export", headers=headers).json()
        bundle = next(item for item in exported["sessions"] if item["session"]["session_id"] == sid)
        self.assertTrue(exported["ai_generated"])
        self.assertTrue(any(item["ai_generated"] for item in bundle["messages"]))
        self.assertEqual([item["quote_message_id"] for item in bundle["messages"]].count(assistant_id), 1)
        self.assertTrue(all("corrects_message_id" in item for item in bundle["messages"]))


if __name__ == "__main__":
    unittest.main()
