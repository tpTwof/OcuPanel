"""上下文预算：把文字换算成保守的 token 估算。

本地没有与平台模型一致的分词器：模型可能换成 DeepSeek 或别的网关，引入第三方
tokenizer 会把"估算"变成"某个模型专用"。这里按字符类别估算，并故意偏高：

- 汉字约 0.6–0.7 token/字，按 0.7 算；
- 英文、数字、标点约 0.25–0.35 token/字符，按 0.3 算。

估算只用来决定"能放多少进上下文"，不用于计费；真实用量以模型返回的 usage 为准
（`llm.stream_reply` 会记日志）。
"""

from __future__ import annotations

import math

CJK_RATIO = 0.7
OTHER_RATIO = 0.3


def estimate_tokens(text: str) -> int:
    """估算一段文字的 token 数；空串返回 0。"""
    if not text:
        return 0
    cjk = sum(
        1
        for char in text
        if "\u3400" <= char <= "\u9fff" or "\uf900" <= char <= "\ufaff"
    )
    other = len(text) - cjk
    return max(1, math.ceil(cjk * CJK_RATIO + other * OTHER_RATIO))


def fit(text: str, budget_tokens: int) -> tuple[str, bool]:
    """取一段文字的前缀，使其估算 token 不超过预算。返回 (前缀, 是否截断)。

    先按"最省 token 的字符也至少要 0.3 token"截出候选窗口，再做二分，避免对
    整份长文档（例如 10 MiB 的 PDF 文本）反复全量扫描。
    """
    if budget_tokens <= 0:
        return "", bool(text)
    window = text[: budget_tokens * 4]
    if estimate_tokens(window) <= budget_tokens:
        return window, len(window) < len(text)
    low, high = 0, len(window)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_tokens(window[:middle]) <= budget_tokens:
            low = middle
        else:
            high = middle - 1
    return window[:low], True
