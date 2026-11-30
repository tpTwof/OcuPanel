"""症状识别的离线回归：否定、时间、对象、眼别与短表单选项。

这些用例固定的是"读到了什么"，不涉及该怎么处置——读错一句话会让后面的分级
全部失效，所以这里逐条钉住。
"""

from __future__ import annotations

import unittest

import support  # noqa: F401 - 把 backend 加进 sys.path

from modules.chat.chat_rules import signals


def read(text: str, answers: dict[str, str] | None = None,
         flags: list[str] | None = None) -> signals.Extracted:
    return signals.extract(text, answers or {}, flags or [])


class NegationTests(unittest.TestCase):
    def test_explicit_denial_does_not_create_symptom(self) -> None:
        extracted = read("没有闪光，就是有点干")
        self.assertNotIn("flashes", extracted.active)
        self.assertIn("flashes", extracted.denials)
        self.assertIn("dryness", extracted.active)

    def test_negation_never_eats_a_positive_phrase(self) -> None:
        # 「看不清」里的「不」不是否定；判成"视力正常"就是最危险的读错。
        extracted = read("右眼看不清")
        self.assertIn("vision_loss", extracted.active)
        self.assertNotIn("vision_loss", extracted.denials)

    def test_fixed_denial_phrase_without_generic_negation(self) -> None:
        extracted = read("眼睛不痛也不红")
        self.assertIn("eye_pain", extracted.denials)
        self.assertIn("red_eye", extracted.denials)
        self.assertNotIn("eye_pain", extracted.active)

    def test_reported_symptom_beats_denial(self) -> None:
        # 同时出现"痛"和否认时，按报告过处理，不把风险判掉。
        extracted = read("妈妈眼睛疼，我说了我没有痛")
        self.assertIn("eye_pain", extracted.active)


class TimeAndSubjectTests(unittest.TestCase):
    TEXT = "没有闪光。去年左眼突然模糊过，这次是我妈妈看不清"

    def test_family_becomes_primary_subject(self) -> None:
        extracted = read(self.TEXT)
        self.assertEqual(extracted.primary_subject, "family")
        self.assertTrue(extracted.describes_family)

    def test_past_self_is_recorded_as_history_only(self) -> None:
        extracted = read(self.TEXT)
        self.assertIn("vision_loss", extracted.historical)
        # 既往的左眼描述不能落到家属的当前主诉上
        self.assertIn("vision_loss", extracted.family_current.signals)

    def test_current_subject_laterality(self) -> None:
        extracted = read(self.TEXT)
        self.assertEqual(extracted.laterality, "unknown")
        self.assertFalse(extracted.laterality_conflict)

    def test_denial_stays_with_the_speaker(self) -> None:
        extracted = read(self.TEXT)
        self.assertIn("flashes", extracted.denials)
        self.assertNotIn("flashes", extracted.active)

    def test_contrast_separates_denial_and_current_symptom(self) -> None:
        extracted = read("之前不疼但是现在右眼突然疼得受不了")
        self.assertIn("severe_pain", extracted.active)

    def test_historical_time_stops_at_turn_boundary(self) -> None:
        extracted = read("去年左眼有过模糊\n右眼像被黑帘挡住")
        self.assertIn("curtain", extracted.active)
        self.assertEqual(extracted.laterality, "right")


class LateralityConflictTests(unittest.TestCase):
    def test_report_and_image_marked_differently(self) -> None:
        extracted = read("报告左眼写 21，图片标右眼，帮我确认哪只眼有病")
        self.assertTrue(extracted.laterality_conflict)
        self.assertEqual(extracted.laterality, "unknown")

    def test_bilateral_report_is_not_a_conflict(self) -> None:
        extracted = read("报告写左眼 21，右眼 18")
        self.assertFalse(extracted.laterality_conflict)

    def test_both_eyes_recognized(self) -> None:
        extracted = read("两眼都干")
        self.assertEqual(extracted.laterality, "both")


class StructuredInputTests(unittest.TestCase):
    def test_flags_map_to_signals_without_text(self) -> None:
        extracted = read("", flags=["curtain"])
        self.assertIn("curtain", extracted.active)
        self.assertTrue(any(fact["source_ref"] == "急症短表单选项" for fact in extracted.facts))

    def test_answers_yes_add_signal(self) -> None:
        extracted = read("眼睛不舒服", answers={"pain": "yes"})
        self.assertIn("eye_pain", extracted.active)

    def test_low_risk_requires_every_question(self) -> None:
        partial = read("眼睛干", answers={"sudden": "no", "vision_loss": "no"})
        self.assertFalse(partial.low_risk_confirmed)
        full = read(
            "眼睛干",
            answers={
                "sudden": "no", "vision_loss": "no", "curtain": "no",
                "flashes": "no", "pain": "no", "trauma": "no",
            },
        )
        self.assertTrue(full.low_risk_confirmed)

    def test_unknown_answer_is_not_a_denial(self) -> None:
        extracted = read("眼睛干", answers={"pain": "unknown"})
        self.assertNotIn("eye_pain", extracted.denials)
        self.assertFalse(extracted.low_risk_confirmed)

    def test_questions_skip_answered_items(self) -> None:
        extracted = read("眼睛干", answers={"sudden": "no"})
        keys = [item["key"] for item in signals.pending_questions(extracted, limit=3)]
        self.assertNotIn("sudden", keys)
        self.assertEqual(len(keys), 3)

    def test_pending_questions_respects_limit(self) -> None:
        extracted = read("眼睛干")
        self.assertEqual(len(signals.pending_questions(extracted, limit=1)), 1)


class PopulationAndAdvisoryTests(unittest.TestCase):
    def test_child_and_pregnancy_are_detected(self) -> None:
        self.assertIn("child_subject", read("孩子眼睛红").active)
        self.assertIn("pregnancy", read("怀孕了眼睛痒").active)

    def test_recent_surgery_detected_but_old_surgery_is_not_recent(self) -> None:
        self.assertIn("recent_eye_surgery", read("白内障术后第三天眼睛疼").active)
        self.assertNotIn("recent_eye_surgery", read("三年前做过白内障手术，现在眼睛干").active)

    def test_medication_questions_are_detected(self) -> None:
        extracted = read("报告写复查，我能停降眼压药吗？")
        self.assertIn("asks_stop_medication", extracted.asks)
        self.assertIn("asks_prior_report", extracted.asks)


if __name__ == "__main__":
    unittest.main()
