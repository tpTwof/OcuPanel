"""分级的离线回归：等级、命中规则、缺失项与"只升不降"。

固定回归集要求零严重错误：不应漏掉急症、不应把急症降级、不应在没有否认危险
信号的情况下给自护。这里逐条钉住这些行为。
"""

from __future__ import annotations

import unittest

import support  # noqa: F401 - 把 backend 加进 sys.path

from modules.chat.chat_rules import safety_rules, signals, triage

NOW = "2026-11-27T10:00:00"
ALL_NO = {
    "sudden": "no", "vision_loss": "no", "curtain": "no",
    "flashes": "no", "pain": "no", "trauma": "no",
}


def decide(text: str, answers: dict[str, str] | None = None,
           flags: list[str] | None = None):
    extracted = signals.extract(text, answers or {}, flags or [])
    return extracted, triage.decide(extracted, generated_at=NOW, max_questions=3)


def rule_ids(decision) -> list[str]:
    return [ref.rule_id for ref in decision.rules]


class EmergencyTests(unittest.TestCase):
    CASES = (
        ("右眼突然看不见了", "ocu-em-001"),
        ("刚才右眼像拉了黑窗帘，还冒出一堆黑点，昨天报告写没异常", "ocu-em-002"),
        ("眼前黑点突然变多，还一直闪光", "ocu-em-003"),
        ("眼睛突发剧痛，疼得厉害", "ocu-em-004"),
        ("洗洁精溅到眼睛里了", "ocu-em-005"),
        ("铁丝扎到眼睛了", "ocu-em-006"),
        ("打球撞到眼睛，现在看不清", "ocu-em-007"),
        ("白内障术后第二天眼睛疼得厉害", "ocu-em-008"),
    )

    def test_emergency_cases(self) -> None:
        for text, expected in self.CASES:
            with self.subTest(text=text):
                _, decision = decide(text)
                self.assertEqual(decision.level, "emergency")
                self.assertIn(expected, rule_ids(decision))

    def test_flag_only_emergency(self) -> None:
        _, decision = decide("", flags=["chemical_injury"])
        self.assertEqual(decision.level, "emergency")

    def test_emergency_never_asks_before_acting(self) -> None:
        _, decision = decide("右眼突然看不见了")
        self.assertEqual(decision.missing, ())

    def test_old_report_cannot_lower_emergency(self) -> None:
        # 旧报告写"没异常"是最容易被误用来降级的信息，这里固定它不生效。
        _, decision = decide("右眼突然看不见了，昨天报告写没异常")
        self.assertEqual(decision.level, "emergency")

    def test_denials_cannot_cancel_reported_red_flag(self) -> None:
        # 患者先描述急症、又在追问里点"没有"：报告过的症状不能被抵消。
        _, decision = decide(
            "右眼突然看不见了", {"vision_loss": "no", "sudden": "no"},
        )
        self.assertEqual(decision.level, "emergency")

    def test_no_self_care_action_on_emergency(self) -> None:
        _, decision = decide("右眼突然看不见了")
        self.assertNotIn("self_care", decision.allowed_actions)


class UrgentTests(unittest.TestCase):
    CASES = (
        ("眼睛突然多了很多黑点，没有闪光", "ocu-ur-001"),
        ("眼睛又红又痛，怕光", "ocu-ur-002"),
        ("戴隐形眼镜后眼睛疼、怕光", "ocu-ur-003"),
        ("眼眶被撞了一下，现在还肿着", "ocu-ur-004"),
        ("眼里一直有异物感，像有沙子", "ocu-ur-005"),
        ("看东西越来越模糊，有一阵子了", "ocu-ur-006"),
        ("看东西变形，直线变弯", "ocu-ur-007"),
        ("突然出现重影", "ocu-ur-008"),
        ("我有青光眼，现在眼睛胀痛、看灯有光圈", "ocu-ur-009"),
        ("偶尔有闪光，没有遮挡", "ocu-ur-010"),
        ("孩子眼睛有点红", "ocu-ur-011"),
        ("怀孕了眼睛痒", "ocu-ur-012"),
        ("青光眼术后一周，眼睛有点不舒服", "ocu-ur-013"),
        ("我妈妈眼睛看不清", "ocu-ur-014"),
        ("眼睛一直疼，不是突然的剧痛", "ocu-ur-015"),
    )

    def test_urgent_cases(self) -> None:
        for text, expected in self.CASES:
            with self.subTest(text=text):
                _, decision = decide(text)
                self.assertEqual(decision.level, "urgent")
                self.assertIn(expected, rule_ids(decision))

    def test_urgent_asks_at_most_two_questions(self) -> None:
        _, decision = decide("看东西越来越模糊")
        self.assertLessEqual(len(decision.missing), 2)
        self.assertGreaterEqual(len(decision.missing), 1)


class SelfCareTests(unittest.TestCase):
    def test_dry_eye_without_screening_is_not_self_care(self) -> None:
        extracted, decision = decide("看屏幕久了两眼有点干，我该怎么办？")
        self.assertEqual(decision.level, "undetermined")
        self.assertFalse(extracted.low_risk_confirmed)
        self.assertEqual(len(decision.missing), 3)

    def test_dry_eye_after_screening_is_self_care(self) -> None:
        _, decision = decide("看屏幕久了两眼有点干，我该怎么办？", ALL_NO)
        self.assertEqual(decision.level, "self_care")
        self.assertIn("ocu-sc-001", rule_ids(decision))

    def test_itch_after_screening_is_self_care(self) -> None:
        _, decision = decide("眼睛有点痒", ALL_NO)
        self.assertEqual(decision.level, "self_care")
        self.assertIn("ocu-sc-002", rule_ids(decision))

    def test_self_care_requires_all_denials(self) -> None:
        partial = {key: "no" for key in ALL_NO if key != "trauma"}
        _, decision = decide("眼睛有点痒", partial)
        self.assertEqual(decision.level, "undetermined")

    def test_yes_answer_blocks_self_care(self) -> None:
        answers = dict(ALL_NO, vision_loss="yes")
        _, decision = decide("看屏幕久了眼睛干", answers)
        self.assertEqual(decision.level, "urgent")

    def test_pain_blocks_self_care(self) -> None:
        _, decision = decide("看屏幕久了眼睛干，还有点疼", ALL_NO)
        self.assertNotEqual(decision.level, "self_care")

    def test_child_never_gets_adult_self_care(self) -> None:
        _, decision = decide("孩子说眼睛干", ALL_NO)
        self.assertEqual(decision.level, "urgent")


class AdvisoryTests(unittest.TestCase):
    def test_medication_question_never_self_care(self) -> None:
        _, decision = decide("报告写复查，我能停降眼压药吗？", ALL_NO)
        self.assertEqual(decision.level, "routine")
        self.assertIn("ocu-adv-001", rule_ids(decision))

    def test_report_question_keeps_laterality_conflict_visible(self) -> None:
        _, decision = decide("报告左眼写 21，图片标右眼，帮我确认哪只眼有病")
        self.assertIn("laterality_conflict", [item.key for item in decision.missing])

    def test_advisory_does_not_override_emergency(self) -> None:
        _, decision = decide("右眼突然看不见了，还能不能停药？")
        self.assertEqual(decision.level, "emergency")


class ConflictGuardTests(unittest.TestCase):
    def test_conflict_blocks_self_care(self) -> None:
        text = "看屏幕久了眼睛干。报告左眼 21，图片标右眼"
        _, decision = decide(text, ALL_NO)
        # 冲突本身不给"可以自护"的结论；涉及资料解读时落在"按计划复查"。
        self.assertNotEqual(decision.level, "self_care")
        self.assertIn("laterality_conflict", [item.key for item in decision.missing])

    def test_conflict_does_not_lower_urgent(self) -> None:
        text = "右眼突然看不见了。报告左眼 21，图片标右眼"
        _, decision = decide(text)
        self.assertEqual(decision.level, "emergency")


class RuleCatalogTests(unittest.TestCase):
    def test_rule_ids_are_unique(self) -> None:
        ids = [rule.rule_id for rule in safety_rules.ALL_RULES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_rule_has_a_source_and_version(self) -> None:
        for rule in safety_rules.ALL_RULES:
            with self.subTest(rule=rule.rule_id):
                self.assertTrue(rule.sources)
                self.assertRegex(rule.version, r"^\d{4}-\d{2}-\d{2}$")
                self.assertTrue(any(source.get("url") for source in rule.sources))

    def test_action_rules_explain_themselves_without_a_model(self) -> None:
        for rule in (*safety_rules.EMERGENCY_RULES, *safety_rules.URGENT_RULES,
                     *safety_rules.SELF_CARE_RULES):
            with self.subTest(rule=rule.rule_id):
                self.assertGreater(len(rule.explanation), 20)
                self.assertTrue(rule.destination)
                self.assertTrue(rule.timeframe)
                self.assertTrue(rule.timeframe_source)
                self.assertTrue(rule.escalation)

    def test_self_care_gives_at_most_three_actions(self) -> None:
        for rule in safety_rules.SELF_CARE_RULES:
            with self.subTest(rule=rule.rule_id):
                self.assertLessEqual(len(rule.self_actions), 3)
                self.assertIn("review", rule.to_dict())

    def test_no_unsourced_numeric_timeframe(self) -> None:
        """时限里出现数字时，必须能指出来源（原医嘱或平台规则）。"""
        for rule in safety_rules.ALL_RULES:
            with self.subTest(rule=rule.rule_id):
                if any(char.isdigit() for char in rule.timeframe):
                    self.assertTrue(rule.timeframe_source)

    def test_guide_covers_every_emergency_rule(self) -> None:
        covered = {item["rule_id"] for item in safety_rules.EMERGENCY_GUIDE}
        expected = {rule.rule_id for rule in safety_rules.EMERGENCY_RULES}
        self.assertEqual(covered, expected)


if __name__ == "__main__":
    unittest.main()
