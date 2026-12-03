import base64
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from src.api.services.telegram_accounts import TelegramAccountService, TelegramAccountServiceError
from src.api.telegram_schemas import (
    TelegramAccountResponse,
    TelegramProxyPoolResponse,
    normalize_phone_input,
)


ROOT = Path(__file__).resolve().parents[1]


def _service(tmp_path: Path, db: Any = None) -> TelegramAccountService:
    settings = SimpleNamespace(
        session_dir=tmp_path,
        telegram_outreach_session_dir=tmp_path / "outreach",
        telegram_encryption_key=base64.b64encode(bytes(range(32))).decode(),
        telegram_code_concurrency=2,
    )
    return TelegramAccountService(db or object(), settings)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+79991234567", "+79991234567"),
        ("79991234567", "+79991234567"),
        ("8 (999) 123-45-67", "+79991234567"),
        ("+7 999 123-45-67", "+79991234567"),
        ("0079991234567", "+79991234567"),
    ],
)
def test_bulk_phone_input_normalization(raw: str, expected: str) -> None:
    assert normalize_phone_input(raw) == expected


def test_bulk_phone_parser_supports_lines_and_csv(tmp_path: Path) -> None:
    service = _service(tmp_path)
    assert service._parse_phone_content("+79991234567\n79991234568") == [
        "+79991234567", "79991234568",
    ]
    assert service._parse_phone_content("phone,brand\n+79991234567,Brand") == ["+79991234567"]


def test_auth_client_refuses_missing_proxy_before_client_creation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    service = _service(tmp_path)

    def fail_client(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("TelegramClient must not be created without a proxy")

    monkeypatch.setattr("src.api.services.telegram_accounts.TelegramClient", fail_client)
    with pytest.raises(TelegramAccountServiceError) as error:
        service._client(1, 12345, "hash", "")
    assert error.value.code == "proxy_required"


def test_auth_client_uses_assigned_socks5_proxy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    captured: dict[str, Any] = {}

    def fake_client(*args: Any, **kwargs: Any) -> None:
        captured.update(kwargs)

    monkeypatch.setattr("src.api.services.telegram_accounts.TelegramClient", fake_client)
    service._client(1, 12345, "hash", "socks5://user:password@127.0.0.1:1080")
    assert captured["proxy"]["addr"] == "127.0.0.1"
    assert captured["proxy"]["rdns"] is True


def test_phone_code_hash_is_encrypted_and_reversible(tmp_path: Path) -> None:
    service = _service(tmp_path)
    plaintext = "telegram-phone-code-hash"
    ciphertext, nonce = service._cipher().encrypt(plaintext)
    assert ciphertext != plaintext.encode()
    assert service._cipher().decrypt(ciphertext, nonce) == plaintext


class _ScalarOneResult:
    def scalar_one_or_none(self) -> None:
        return None


class _NoProxySession:
    async def execute(self, _query: Any) -> _ScalarOneResult:
        return _ScalarOneResult()


@pytest.mark.asyncio
async def test_proxy_allocation_fails_closed_when_pool_is_empty(tmp_path: Path) -> None:
    service = _service(tmp_path)
    with pytest.raises(TelegramAccountServiceError) as error:
        await service._allocate_proxy(_NoProxySession())
    assert error.value.code == "no_free_proxy"


class _AsyncContext:
    def __init__(self, value: Any) -> None:
        self.value = value

    async def __aenter__(self) -> Any:
        return self.value

    async def __aexit__(self, *_args: Any) -> None:
        return None


class _QueueSession:
    def begin(self) -> _AsyncContext:
        return _AsyncContext(None)

    async def scalar(self, _query: Any) -> int:
        return 2

    async def execute(self, _query: Any) -> None:
        raise AssertionError("No account may be claimed when both authorization slots are occupied")


class _QueueDB:
    def async_session(self) -> _AsyncContext:
        return _AsyncContext(_QueueSession())


@pytest.mark.asyncio
async def test_code_queue_respects_two_active_authorizations(tmp_path: Path) -> None:
    service = _service(tmp_path, db=_QueueDB())
    await service._process_code_queue(user_id=11)


def test_telegram_proxy_migration_is_in_current_history() -> None:
    scripts = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    heads = scripts.get_heads()
    assert len(heads) == 1
    revisions = {item.revision for item in scripts.walk_revisions()}
    assert "p8q9r0s1t2u3" in revisions


def test_monitoring_migration_avoids_bulk_backfill() -> None:
    source = (ROOT / "alembic/versions/q9r0s1t2u3v4_add_telegram_monitoring.py").read_text(encoding="utf-8")
    assert "UPDATE creator_messages" not in source
    assert "CREATE INDEX CONCURRENTLY" in source


@pytest.mark.asyncio
async def test_bulk_allows_more_than_one_hundred_accounts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    now = datetime.now(timezone.utc)

    async def prepare(_user_id: int, phone: str, _brand_id: int | None) -> TelegramAccountResponse:
        return TelegramAccountResponse(
            id=1,
            phone=phone,
            login=phone,
            username=None,
            brand_id=None,
            status="code_request_queued",
            action_required=None,
            platform="telegram",
            provider="telethon",
            rotation_enabled=False,
            created_at=now,
            updated_at=now,
            proxy_assigned=True,
        )

    async def proxy_pool() -> TelegramProxyPoolResponse:
        return TelegramProxyPoolResponse(total=150, available=50, assigned=100, disabled=0)

    monkeypatch.setattr(service, "_prepare_account", prepare)
    monkeypatch.setattr(service, "proxy_pool", proxy_pool)
    monkeypatch.setattr(service, "_schedule_code_queue", lambda _user_id: None)
    content = "\n".join(f"+7999{index:07d}" for index in range(101))

    result = await service.add_accounts(11, content, None)

    assert len(result.accounts) == 101
    assert result.rejected == []
    assert result.available_proxies == 50
