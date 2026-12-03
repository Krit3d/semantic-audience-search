import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.workers import telegram_outreach_worker as worker_module


def _worker(tmp_path: Path, proxy_url: str | None) -> worker_module.TelegramOutreachWorker:
    settings = SimpleNamespace(
        session_dir=tmp_path,
        proxy_url=proxy_url,
        api_base_url="https://api.example.invalid",
        api_id=1,
        api_hash="test",
        device_model="Desktop",
        app_version="1.0",
        system_version="Windows 10",
        lang_code="en",
    )
    return worker_module.TelegramOutreachWorker(object(), settings, asyncio.Event())


@pytest.mark.asyncio
async def test_missing_proxy_prevents_telegram_client_creation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    worker = _worker(tmp_path, None)
    monkeypatch.setattr(worker, "_find_session", lambda: (tmp_path / "account.session", None))

    def fail_client(*args, **kwargs):
        raise AssertionError("TelegramClient must not be created without a proxy")

    monkeypatch.setattr(worker_module, "TelegramClient", fail_client)
    assert await worker.init_telethon() is False
    assert worker.client is None


@pytest.mark.asyncio
async def test_invalid_proxy_prevents_telegram_client_creation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    worker = _worker(tmp_path, "not-a-proxy")
    monkeypatch.setattr(worker, "_find_session", lambda: (tmp_path / "account.session", None))

    def fail_client(*args, **kwargs):
        raise AssertionError("TelegramClient must not be created with an invalid proxy")

    monkeypatch.setattr(worker_module, "TelegramClient", fail_client)
    assert await worker.init_telethon() is False
    assert worker.client is None


@pytest.mark.asyncio
async def test_managed_session_without_proxy_is_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    worker = _worker(tmp_path, None)
    session_path = tmp_path / "telegram_1.session"
    session_path.write_bytes(b"")
    session_path.with_suffix(".json").write_text(
        '{"api_id": 1, "api_hash": "test", "proxy_url": null}',
        encoding="utf-8",
    )

    def fail_client(*args, **kwargs):
        raise AssertionError("Managed TelegramClient must not be created without a proxy")

    monkeypatch.setattr(worker_module, "TelegramClient", fail_client)

    async def mark_unavailable(*args, **kwargs):
        return None

    monkeypatch.setattr(worker, "_mark_unavailable", mark_unavailable)
    account = SimpleNamespace(id=1, user_id=1)
    assert await worker._connect_managed(account) is False
