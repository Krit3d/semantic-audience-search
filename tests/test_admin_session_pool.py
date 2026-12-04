from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from src.api.admin_session_schemas import (
    AdminSessionListResponse,
    AdminSessionResponse,
    AdminSessionSummary,
)
from src.api.dependencies import get_current_user
from src.api.routers.admin.session_pool import get_session_pool_service, router
from src.api.services.admin_session_files import AdminSessionFileService, LOCATIONS, PROJECT_ROOT, SESSION_ROOT
from src.api.services.admin_session_pool import phone_mask
from src.db.models import User


def session_response() -> AdminSessionResponse:
    return AdminSessionResponse(
        id=7,
        alias="Contact 007",
        phone_mask="+7 ••• ••• •• 45 67",
        proxy_display="192.0.2.10:8080",
        location="pool",
        status="paused",
        enabled=False,
        health="paused",
        restart_required=False,
        last_heartbeat_at=None,
        last_error_code=None,
        processed_total=0,
        validations_total=0,
    )


class FakeService:
    def __init__(self) -> None:
        self.admin_id: int | None = None

    async def list(self) -> AdminSessionListResponse:
        return AdminSessionListResponse(
            summary=AdminSessionSummary(
                total=1,
                available=0,
                assigned=0,
                paused=1,
                errors=0,
                online=0,
                restart_required=0,
            ),
            sessions=[session_response()],
        )

    async def register_existing(self, admin_id: int):
        self.admin_id = admin_id
        return {"imported": 1, "duplicates": 0, "rejected": 0, "sessions": [session_response().model_dump()]}


def make_app(is_admin: bool, service: FakeService) -> FastAPI:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/admin")

    async def user() -> User:
        return User(id=11, email="user@example.invalid", password_hash="", is_active=True, is_admin=is_admin)

    app.dependency_overrides[get_current_user] = user
    app.dependency_overrides[get_session_pool_service] = lambda: service
    return app


@pytest.mark.asyncio
async def test_pool_is_admin_only_and_contains_only_masked_phone() -> None:
    service = FakeService()
    app = make_app(False, service)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        forbidden = await client.get("/api/v1/admin/telegram-sessions")
        upload_forbidden = await client.post("/api/v1/admin/telegram-sessions/register-existing")
    assert forbidden.status_code == 403
    assert upload_forbidden.status_code == 403

    app.dependency_overrides[get_current_user] = lambda: User(
        id=11,
        email="admin@example.invalid",
        password_hash="",
        is_active=True,
        is_admin=True,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/admin/telegram-sessions")
        registered = await client.post("/api/v1/admin/telegram-sessions/register-existing")
    assert response.status_code == 200
    assert response.json()["sessions"][0]["phone_mask"] == "+7 ••• ••• •• 45 67"
    assert "+79991234567" not in response.text
    assert registered.status_code == 200
    assert service.admin_id == 11


def test_session_file_validation_and_path_safety() -> None:
    service = AdminSessionFileService(object(), SimpleNamespace())
    service._validate_session_content(b"SQLite format 3\x00payload")
    with pytest.raises(Exception):
        service._validate_session_content(b"not-a-sqlite-session")
    with pytest.raises(Exception):
        service._safe_path("pool", "../outside.session")


def test_move_files_is_atomic_and_retry_safe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    monkeypatch.setitem(LOCATIONS, "pool", source)
    monkeypatch.setitem(LOCATIONS, "contact", destination)
    session_content = b"SQLite format 3\x00payload"
    (source / "example.session").write_bytes(session_content)
    (source / "example.json").write_text('{"api_id": 1, "api_hash": "hash"}', encoding="utf-8")
    (source / "example.safety.json").write_text("{}", encoding="utf-8")
    service = AdminSessionFileService(object(), SimpleNamespace())

    service._move_files("pool", "contact", "example.session")
    assert not (source / "example.session").exists()
    assert (destination / "example.session").read_bytes() == session_content
    assert (destination / "example.safety.json").exists()

    # A retry after a partial or completed move must not duplicate or fail.
    service._move_files("pool", "contact", "example.session")
    assert (destination / "example.session").read_bytes() == session_content


def test_phone_mask_uses_only_prefix_and_last_four() -> None:
    row = SimpleNamespace(phone_prefix="+7", phone_last4="4567")
    assert phone_mask(row) == "+7 ••• ••• •• 45 67"


def test_session_root_is_project_sessions_directory() -> None:
    assert SESSION_ROOT == PROJECT_ROOT / "sessions"
    assert (PROJECT_ROOT / "src").is_dir()
