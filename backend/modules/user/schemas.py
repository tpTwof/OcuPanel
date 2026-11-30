"""账户接口的请求结构。

患者不再自带模型凭据：平台模型由服务端配置，账号只负责身份与历史归属。
"""

from pydantic import BaseModel, ConfigDict, Field, SecretStr

MAX_AVATAR_BYTES = 2 * 1024 * 1024
MAX_AVATAR_BASE64_LENGTH = 4 * ((MAX_AVATAR_BYTES + 2) // 3)


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=6, max_length=128)
    display_name: str = Field("", max_length=32)


class LoginRequest(BaseModel):
    username: str
    password: str


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(None, max_length=32)
    avatar: str | None = Field(None, min_length=1, max_length=MAX_AVATAR_BASE64_LENGTH)


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: SecretStr = Field(..., min_length=1, max_length=128)
    new_password: SecretStr = Field(..., min_length=6, max_length=128)
