"""患者自助问询：症状事实、危险信号分流、行动卡、复评与摘要。

这是患者主线上唯一的业务入口。旧聊天、报告与人工工作台的接口都已下线，
不存在绕过本模块安全规则的旁路。
"""

from modules.chat.chat_rules.models import ActionCard, CareDecision, PatientAction, PatientFact

__all__ = ["ActionCard", "CareDecision", "PatientAction", "PatientFact"]
