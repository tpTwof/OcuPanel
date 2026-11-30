"""Base patient conversation types."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CareSession:
    session_id: str
    conversation_id: str | None
    user_id: str | None
    title: str
    status: str
    created_at: str
    updated_at: str
    last_card_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
            "title": self.title,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_card_id": self.last_card_id,
        }

AI_DISCLOSURE = (
    "本内容由 AI 按平台已发布规则生成，用于帮你决定下一步去哪里、现在做什么，"
    "不是医学诊断，也不代表平台已接诊、已预约或已签发任何医学文书。"
)


PLATFORM_LIMITS = (
    "平台内全程自助：不提供人工接诊、病例派单、人工审核或人工签发。",
    "需要现场检查时，指引会给出就医方向，由你自行联系平台外的医疗机构。",
    "不提供确诊、排除严重疾病、处方、新的剂量或疗程，也不代办停换药。",
    "资料与影像只作为待核对的信息，旧报告不能降低当前的紧急程度。",
)
