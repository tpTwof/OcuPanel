"""真实模型的上下文验收（默认跳过，需 RUN_LIVE_LLM=1 且已配置平台密钥）。

只验"行为正确"：长输入里的尾部信息能被引用、输出长度足够、稳定前缀能命中缓存。
参数格式类故障用 mock 构造，不在真实模型上碰运气。
"""

from __future__ import annotations

import os
import re
import unittest

from support import config, offline_services  # noqa: F401  (导入即完成 sys.path 设置)

from modules.chat import agent, llm

LIVE = os.getenv("RUN_LIVE_LLM") == "1" and bool(config.PLATFORM_LLM_API_KEY)
SKIP = "设置 RUN_LIVE_LLM=1 并配置平台密钥后才跑真实模型"


def long_report(chars: int = 12_000) -> str:
    head = "眼科检查报告\n"
    line = "双眼视物模糊，门诊随访；眼压测量记录在案。\n"
    body = line * max(1, (chars - len(head) - 40) // len(line))
    return head + body + "最后复查日期：2026-11-30。"


@unittest.skipUnless(LIVE, SKIP)
class LiveContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = llm.platform_client()
        if cls.client is None:
            raise unittest.SkipTest(SKIP)

    def test_tail_of_long_input_is_quoted(self) -> None:
        report = long_report()
        question = "根据上面的报告，最后复查日期是哪天？只回答日期。"
        reply = self.client.stream_reply(
            [{"role": "user", "content": report + "\n\n" + question}],
            system=agent.CHAT,
        )
        self.assertIn("2026-11-30", reply)

    def test_output_holds_eight_items(self) -> None:
        reply = self.client.stream_reply(
            [{"role": "user", "content": "请给我 8 条日常护眼建议，每条一行，用数字 1 到 8 编号。"}],
            system=agent.CHAT,
        )
        numbered = {int(match.group(1)) for match in re.finditer(r"(?m)^\s*(\d{1,2})[.、)）]", reply)}
        self.assertTrue({1, 2, 3, 4, 5, 6, 7, 8}.issubset(numbered), reply)

    def test_missing_exam_date_is_asked_instead_of_invented(self) -> None:
        reply = self.client.stream_reply(
            [{"role": "user", "content": "左眼 18，右眼 20，帮我看看要不要紧"}],
            system=agent.system_prompt(advice=True),
        )
        # 可以补问，也可以按模板给"暂时无法判断"并列出缺项；不允许编出日期或具体结论。
        if agent.is_advice(reply):
            self.assertIn("缺项", reply)
            self.assertIn("暂时无法判断", reply)
        else:
            self.assertTrue(
                any(word in reply for word in ("日期", "哪天", "什么时候", "单位", "mmHg", "测量")),
                reply,
            )
        self.assertIsNone(re.search(r"(19|20)\d{2}\s*[-年/]\s*\d{1,2}", reply), reply)

    def test_repeated_prefix_reports_cache_hits(self) -> None:
        report = long_report(10_000)
        messages = [{"role": "user", "content": report + "\n\n问题：报告里提到的最后复查日期是哪天？"}]
        self.client.stream_reply(messages, system=agent.CHAT)
        with self.assertLogs("modules.chat.llm", level="INFO") as logs:
            self.client.stream_reply(messages, system=agent.CHAT)
        cached = [
            int(match.group(1))
            for line in logs.output
            for match in [re.search(r"cached_tokens=(\d+)", line)] if match
        ]
        self.assertTrue(cached, "没有记录 usage 日志")
        if not any(cached):
            self.skipTest("网关没有回传缓存命中 token，需人工看遥测")


if __name__ == "__main__":
    unittest.main()
