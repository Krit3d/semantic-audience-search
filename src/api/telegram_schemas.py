import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


_PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_phone(value: str) -> str:
    normalized = re.sub(r"[\s()\-]", "", value.strip())
    if not _PHONE_RE.fullmatch(normalized):
        raise ValueError("phone must be in international format, for example +79991234567")
    return normalized


class TelegramAccountCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: str = Field(strict=True, min_length=8, max_length=32)
    brand_id: int | None = Field(default=None, strict=True, gt=0)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return normalize_phone(value)


class TelegramAccountConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str | None = Field(default=None, strict=True, min_length=1, max_length=32)
    password: str | None = Field(default=None, strict=True, min_length=1, max_length=1024)

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = re.sub(r"[\s-]", "", value.strip())
        if not normalized:
            raise ValueError("code must not be empty")
        return normalized

    @model_validator(mode="after")
    def require_action(self) -> "TelegramAccountConfirmRequest":
        if self.code is None and self.password is None:
            raise ValueError("code or password is required")
        return self


class TelegramAccountResponse(BaseModel):
    id: int
    phone: str
    login: str
    username: str | None
    brand_id: int | None
    status: str
    action_required: str | None
    platform: str
    provider: str
    rotation_enabled: bool
    created_at: datetime
    updated_at: datetime


class TelegramAccountDeleteResponse(BaseModel):
    status: str
    id: int
    login: str
    was_last_account: bool
