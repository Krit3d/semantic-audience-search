import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


_PHONE_RE = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_phone(value: str) -> str:
    normalized = re.sub(r"[\s()\-]", "", value.strip())
    if not _PHONE_RE.fullmatch(normalized):
        raise ValueError("phone must be in international format, for example +79991234567")
    return normalized


def normalize_phone_input(value: str) -> str:
    """Accept common pasted formats while requiring an identifiable country code."""
    raw = value.strip()
    if not raw or re.search(r"[A-Za-zА-Яа-я]", raw):
        raise ValueError("phone contains invalid characters")
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("00") and digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("8"):
        digits = f"7{digits[1:]}"
    return normalize_phone(f"+{digits}")


class TelegramAccountCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: str = Field(strict=True, min_length=8, max_length=32)
    brand_id: int | None = Field(default=None, strict=True, gt=0)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        return normalize_phone_input(value)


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
    proxy_assigned: bool = False
    retry_at: datetime | None = None


class TelegramAccountBulkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(strict=True, min_length=1, max_length=200_000)
    brand_id: int | None = Field(default=None, strict=True, gt=0)


class TelegramRejectedPhone(BaseModel):
    value: str
    reason: str


class TelegramAccountBulkResponse(BaseModel):
    accounts: list[TelegramAccountResponse]
    rejected: list[TelegramRejectedPhone]
    available_proxies: int


class TelegramProxyImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(strict=True, min_length=1, max_length=200_000)


class TelegramProxyImportResponse(BaseModel):
    imported: int
    duplicates: int
    rejected: int
    available: int


class TelegramProxyPoolResponse(BaseModel):
    total: int
    available: int
    assigned: int
    disabled: int


class TelegramMessageMetrics(BaseModel):
    messages_total: int = 0
    messages_last_hour: int = 0
    messages_today: int = 0
    authors_total: int = 0
    authors_last_hour: int = 0
    authors_today: int = 0
    last_sent_at: datetime | None = None


class TelegramMonitoringAccount(BaseModel):
    id: int
    phone: str
    username: str | None
    status: str
    authorized: bool
    working: bool
    proxy_id: int | None
    proxy_enabled: bool
    last_seen_at: datetime | None
    last_error_code: str | None
    metrics: TelegramMessageMetrics


class TelegramMonitoringTotals(BaseModel):
    accounts_total: int
    authorized: int
    working: int
    needs_attention: int
    with_proxy: int
    messages_total: int
    messages_last_hour: int
    messages_today: int
    authors_total: int
    authors_last_hour: int
    authors_today: int


class TelegramMonitoringProxyPool(BaseModel):
    total: int
    available: int
    assigned: int
    assigned_to_profile: int
    disabled: int


class TelegramMonitoringResponse(BaseModel):
    profile_id: int
    generated_at: datetime
    health_stale_after_seconds: int
    hour_start: datetime
    day_start: datetime
    totals: TelegramMonitoringTotals
    proxies: TelegramMonitoringProxyPool
    accounts: list[TelegramMonitoringAccount]


class TelegramAccountDeleteResponse(BaseModel):
    status: str
    id: int
    login: str
    was_last_account: bool
