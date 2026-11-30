"""HTTP inputs for compatibility assessment routes."""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from modules.chat.schemas import MAX_TEXT, VALID_ANSWERS


def _clean_answers(value: dict[str, str]) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for key, answer in (value or {}).items():
        text = str(answer or "").strip().lower()
        if text in VALID_ANSWERS:
            cleaned[str(key)] = text
    return cleaned


class IntakeRequest(BaseModel):
    """开始一次问询。接受症状描述、急症选项和结构化回答。"""

    model_config = ConfigDict(extra="forbid")

    text: str = ""
    answers: dict[str, str] = Field(default_factory=dict)
    flags: list[str] = Field(default_factory=list)

    @field_validator("text")
    @classmethod
    def _limit_text(cls, value: str) -> str:
        return (value or "").strip()[:MAX_TEXT]

    @field_validator("answers")
    @classmethod
    def _answers(cls, value: dict[str, str]) -> dict[str, str]:
        return _clean_answers(value)

    @field_validator("flags")
    @classmethod
    def _flags(cls, value: list[str]) -> list[str]:
        allowed = {str(item)[:40] for item in value or [] if item}
        return sorted(allowed)


class ContinueRequest(BaseModel):
    """追问回答或复评：补充文字、结构化回答，或两者都给。"""

    model_config = ConfigDict(extra="forbid")

    text: str = ""
    answers: dict[str, str] = Field(default_factory=dict)

    @field_validator("text")
    @classmethod
    def _limit_text(cls, value: str) -> str:
        return (value or "").strip()[:MAX_TEXT]

    @field_validator("answers")
    @classmethod
    def _answers(cls, value: dict[str, str]) -> dict[str, str]:
        return _clean_answers(value)
