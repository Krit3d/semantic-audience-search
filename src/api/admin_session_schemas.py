from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

AdminSessionLocation = Literal["pool", "contact", "crawler", "parser"]


class AdminSessionResponse(BaseModel):
    id: int
    alias: str
    phone_mask: str
    proxy_display: str | None
    location: AdminSessionLocation
    status: str
    enabled: bool
    health: str
    restart_required: bool
    last_heartbeat_at: datetime | None
    last_error_code: str | None
    processed_total: int
    validations_total: int
    auth_status: str = "ok"
    last_auth_error: str | None = None


class AdminSessionSummary(BaseModel):
    total: int
    available: int
    assigned: int
    paused: int
    errors: int
    online: int
    restart_required: int


class AdminSessionListResponse(BaseModel):
    summary: AdminSessionSummary
    sessions: list[AdminSessionResponse]


class AdminSessionMoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    destination: AdminSessionLocation


class AdminSessionEnabledRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(strict=True)


class AdminSessionMutationResponse(BaseModel):
    session: AdminSessionResponse
    duplicate: bool = False


class AdminSessionImportResponse(BaseModel):
    imported: int
    duplicates: int
    rejected: int
    sessions: list[AdminSessionResponse]


class AdminSessionHeartbeatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    storage_name: str = Field(strict=True, min_length=1, max_length=255)
    location: AdminSessionLocation = "contact"
    processed_total: int = Field(default=0, strict=True, ge=0)
    validations_total: int = Field(default=0, strict=True, ge=0)
    last_error_code: str | None = Field(default=None, strict=True, max_length=100)


class AdminSessionUploadMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alias: str = Field(strict=True, min_length=1, max_length=100)
    phone: str = Field(strict=True, min_length=8, max_length=32)
    location: AdminSessionLocation = "pool"
    proxy_url: str | None = Field(default=None, strict=True, max_length=2048)


class AdminProxyResponse(BaseModel):
    id: int
    display: str
    enabled: bool
    health: str
    assigned_session_id: int | None
    assigned_alias: str | None
    assigned_location: AdminSessionLocation | None
    last_check_at: datetime | None
    last_error_code: str | None


class AdminProxySummary(BaseModel):
    total: int
    available: int
    assigned: int
    disabled: int
    online: int


class AdminProxyListResponse(BaseModel):
    summary: AdminProxySummary
    proxies: list[AdminProxyResponse]


class AdminProxyImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(strict=True, min_length=1, max_length=200_000)


class AdminProxyImportResponse(BaseModel):
    imported: int
    duplicates: int
    rejected: int
    total: int
    available: int


class AdminSessionAssignProxiesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_ids: list[int] = Field(min_length=1)


class AdminSessionAssignProxiesResponse(BaseModel):
    sessions: list[AdminSessionResponse]
    rejected: list[dict[str, str]]


class AdminSessionBulkCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phones: str = Field(strict=True, min_length=1, max_length=200_000)
    location: AdminSessionLocation = "contact"
    concurrency: int = Field(default=4, strict=True, ge=1, le=8)


class AdminSessionRejectedPhone(BaseModel):
    value: str
    reason: str


class AdminSessionBulkCreateResponse(BaseModel):
    accounts: list[AdminSessionResponse]
    rejected: list[AdminSessionRejectedPhone]


class AdminSessionConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str | None = Field(default=None, strict=True, max_length=32)
    password: str | None = Field(default=None, strict=True, max_length=1024)
