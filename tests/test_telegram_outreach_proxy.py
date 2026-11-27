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
