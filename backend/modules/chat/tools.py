"""Tools exposed to the authenticated conversation agent."""

from base64 import b64encode
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from core.exceptions import ApplicationError
from modules.chat.chat_rules import service as rules
from modules.chat.llm import LLMClient
from modules.chat.schemas import MessageRequest
from modules.files import service as files
from modules.knowledge.service import retrieve_patient_education


class PressureReading(BaseModel):
    eye: Literal["left", "right"]
    unit: Literal["mmHg", "kPa"]
    method: str = Field(min_length=1, max_length=60)
    date: date
    value: Decimal = Field(allow_inf_nan=False)


@tool
def compare_readings(first: PressureReading, second: PressureReading) -> dict:
    """比较附件中同一人两次明确的眼压读数。两条记录按日期从早到晚传入。"""
    if (first.eye != second.eye or first.unit != second.unit
            or first.method.strip().casefold() != second.method.strip().casefold()
            or first.date >= second.date):
        return {"comparable": False, "reason": "请核对眼别、单位、测量方法和日期"}
    relation = "相同"
    if first.value != second.value:
        relation = "后一次较高" if first.value < second.value else "后一次较低"
    return {"comparable": True, "relation": relation}


@dataclass
class TurnTools:
    user_id: str
    session_id: str
    request: MessageRequest
    user_texts: tuple[str, ...]
    client: LLMClient
    assessment: dict | None = None
    symptoms: str = ""

    def accepts_symptoms(self, text: str) -> bool:
        return all(
            any(part in original for original in self.user_texts)
            for part in text.splitlines() if part.strip()
        )

    def bind(self):
        @tool
        def evaluate(symptoms: str = "") -> dict:
            """评估当前会话。symptoms 填用户明确陈述的症状原话，可按行列出，或留空。"""
            if not self.accepts_symptoms(symptoms):
                return {"error": "请使用用户明确陈述的症状原话，或留空"}
            self.symptoms = symptoms
            self.assessment = rules.evaluate(
                self.session_id, symptoms, self.request.answers, self.request.flags,
            )
            return self.assessment

        @tool
        def read(attachment_id: str) -> dict:
            """读取当前会话已上传的文件或图片。使用上下文中给出的附件 ID。"""
            try:
                name, content, image = files.read_for_chat(self.user_id, self.session_id, attachment_id)
            except ApplicationError as error:
                if error.status_code != 404:
                    raise
                return {"error": "附件不存在"}
            if image is not None:
                content = self.client.read_image(f"data:{content};base64,{b64encode(image).decode('ascii')}")
            return {"name": name, "content": content, "readable": bool(content)}

        @tool
        def search_education(query: str) -> list[dict]:
            """检索眼健康科普，用于解释概念、检查和可能的原因。"""
            return retrieve_patient_education(query)

        return [evaluate, read, search_education, compare_readings]
