from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from src.api.dependencies import get_current_user
from src.api.routers.crm.outreach import get_auto_outreach_service, router
from src.api.services import auto_outreach as auto_outreach_module
from src.api.schemas import (
    AutoOutreachAccountItem,
    AutoOutreachAuthorItem,
    AutoOutreachPreviewResponse,
    AutoOutreachResultItem,
    AutoOutreachRunResponse,
)
from src.api.services.auto_outreach import (
    AutoOutreachService,
    AutoOutreachServiceError,
    OutreachCandidate,
    OutreachMessageGenerator,
    OutreachSnapshot,
)
from src.config.config import Settings
from src.db.models import Brand, SenderAccount, User

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)


def candidate(deal_id: int = 21) -> OutreachCandidate:
    return OutreachCandidate(
        deal_id=deal_id,
        account_id=31,
        author_username="author",
    )


def brand() -> Brand:
    return Brand(
        id=5,
        user_id=11,
        name="Luma",
        category="Косметика",
        status="Активен",
        desc="Уходовая косметика для чувствительной кожи",
        kb={
            "short": "Мягкий ежедневный уход",
            "products": [{"name": "Крем Luma", "desc": "Увлажняющий крем"}],
            "usp": ["Минималистичный состав"],
            "forbidden": ["медицинские обещания"],
        },
        created_at=NOW,
        updated_at=NOW,
    )


def sender(sender_id: int = 7) -> SenderAccount:
    return SenderAccount(
        id=sender_id,
        user_id=11,
        platform="telegram",
        provider="telethon",
        login="sender",
        normalized_login="sender",
        status="ok",
        rotation_enabled=True,
        created_at=NOW,
        updated_at=NOW,
    )


@pytest.mark.asyncio
async def test_deepseek_generator_uses_only_brand_context() -> None:
    completions = AsyncMock()
    completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Здравствуйте! Представляю бренд Luma. Будем рады обсудить сотрудничество."))]
    )
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    settings = Settings.model_construct(
        deepseek_api_key="secret",
        deepseek_base_url="https://api.deepseek.com/v1",
        deepseek_llm_model="deepseek-v4-flash",
    )
    generator = OutreachMessageGenerator(settings, client=client)

    text = await generator.generate(brand())

    assert text.startswith("Здравствуйте!")
    kwargs = completions.create.await_args.kwargs
    assert kwargs["model"] == "deepseek-v4-flash"
    assert kwargs["temperature"] == 1.0
    prompt = kwargs["messages"][1]["content"]
    assert "Luma" in prompt
    for unused_value in (
        "Крем Luma",
        "Уходовая косметика",
        "Минималистичный состав",
        "медицинские обещания",
        "@author",
        "Анна о стиле",
        "повседневные образы",
        "Fashion",
        "Эксперт по личному стилю",
        "Reels",
        "Интеграция",
    ):
        assert unused_value not in prompt


@pytest.mark.asyncio
async def test_generator_retries_message_that_was_used_in_an_earlier_run() -> None:
    previous = "Здравствуйте! Представляю Luma. Обсудим возможное сотрудничество?"
    unique = "Добрый день! Команда Luma хотела бы обсудить сотрудничество. Вам это интересно?"
    generator = SimpleNamespace(generate=AsyncMock(side_effect=[previous, previous, unique]))
    service = AutoOutreachService(AsyncMock(), Settings.model_construct(), generator=generator)
    snapshot = OutreachSnapshot(
        brand=brand(),
        candidates=[candidate()],
        senders=[sender()],
        total_deals=1,
        already_contacted_count=0,
        unsupported_count=0,
        previous_messages=frozenset({previous}),
    )
    service._snapshot = AsyncMock(return_value=snapshot)
    service._queue_candidate = AsyncMock(return_value=AutoOutreachResultItem(
        deal_id=21,
        account_id=31,
        author_handle="@author",
        status="queued",
    ))

    result = await service.run(11, 5)

    assert result.queued_count == 1
    assert generator.generate.await_count == 3
    assert all(call.args == (snapshot.brand,) for call in generator.generate.await_args_list)
    assert service._queue_candidate.await_args.args[2] == unique


@pytest.mark.asyncio
async def test_generator_does_not_queue_duplicate_messages_within_one_run() -> None:
    first = "Здравствуйте! Представляю Luma. Обсудим возможное сотрудничество?"
    second = "Добрый день! Команда Luma хотела бы обсудить сотрудничество. Вам это интересно?"
    generator = SimpleNamespace(generate=AsyncMock(side_effect=[first, first, second]))
    service = AutoOutreachService(AsyncMock(), Settings.model_construct(), generator=generator)
    service._snapshot = AsyncMock(return_value=OutreachSnapshot(
        brand=brand(),
        candidates=[candidate(21), candidate(22)],
        senders=[sender()],
        total_deals=2,
        already_contacted_count=0,
        unsupported_count=0,
    ))
    service._queue_candidate = AsyncMock(side_effect=[
        AutoOutreachResultItem(deal_id=21, account_id=31, author_handle="@author", status="queued"),
        AutoOutreachResultItem(deal_id=22, account_id=31, author_handle="@author", status="queued"),
    ])

    result = await service.run(11, 5)

    assert result.queued_count == 2
    assert generator.generate.await_count == 3
    queued_texts = [call.args[2] for call in service._queue_candidate.await_args_list]
    assert queued_texts == [first, second]


@pytest.mark.asyncio
async def test_generation_failure_does_not_queue_generic_fallback() -> None:
    generator = SimpleNamespace(generate=AsyncMock(side_effect=ValueError("LLM failed")))
    service = AutoOutreachService(AsyncMock(), Settings.model_construct(), generator=generator)
    snapshot = OutreachSnapshot(
        brand=brand(),
        candidates=[candidate()],
        senders=[sender()],
        total_deals=1,
        already_contacted_count=0,
        unsupported_count=0,
    )
    service._snapshot = AsyncMock(return_value=snapshot)
    service._queue_candidate = AsyncMock()

    result = await service.run(11, 5)

    assert result.failed_count == 1
    assert result.queued_count == 0
    service._queue_candidate.assert_not_awaited()


@pytest.mark.asyncio
async def test_outreach_requires_working_sender_before_generation() -> None:
    generator = SimpleNamespace(generate=AsyncMock())
    service = AutoOutreachService(AsyncMock(), Settings.model_construct(), generator=generator)
    service._snapshot = AsyncMock(return_value=OutreachSnapshot(
        brand=brand(),
        candidates=[candidate()],
        senders=[],
        total_deals=1,
        already_contacted_count=0,
        unsupported_count=0,
    ))

    with pytest.raises(AutoOutreachServiceError) as error:
        await service.run(11, 5)

    assert error.value.code == "telegram_account_required"
    generator.generate.assert_not_awaited()


class FakeOutreachService:
    def __init__(self) -> None:
        self.run_calls: list[tuple[int, int, list[int]]] = []
        self.closed = False

    async def preview(self, user_id: int, brand_id: int) -> AutoOutreachPreviewResponse:
        return AutoOutreachPreviewResponse(
            brand_id=brand_id,
            brand_name="Luma",
            total_deals=1,
            eligible_count=1,
            already_contacted_count=0,
            unsupported_count=0,
            authors=[AutoOutreachAuthorItem(deal_id=21, account_id=31, author_name="Автор", author_handle="@author")],
            accounts=[AutoOutreachAccountItem(id=7, login="sender")],
        )

    async def run(self, user_id: int, brand_id: int, deal_ids: list[int]) -> AutoOutreachRunResponse:
        self.run_calls.append((user_id, brand_id, deal_ids))
        return AutoOutreachRunResponse(
            queued_count=1,
            skipped_count=0,
            failed_count=0,
            results=[AutoOutreachResultItem(
                deal_id=21,
                account_id=31,
                author_handle="@author",
                status="queued",
                sender_login="sender",
            )],
        )

    async def close(self) -> None:
        self.closed = True


def make_app(service: FakeOutreachService) -> FastAPI:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/crm")

    async def user() -> User:
        return User(id=11, email="owner@example.invalid", password_hash="")

    app.dependency_overrides[get_current_user] = user
    app.dependency_overrides[get_auto_outreach_service] = lambda: service
    return app


@pytest.mark.asyncio
async def test_outreach_routes_preview_and_confirmed_run() -> None:
    service = FakeOutreachService()
    transport = httpx.ASGITransport(app=make_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        preview = await client.get("/api/v1/crm/outreach/preview?brand_id=5")
        run = await client.post("/api/v1/crm/outreach", json={"brand_id": 5, "deal_ids": [21], "confirmed": True})

    assert preview.status_code == 200
    assert preview.json()["accounts"][0]["login"] == "sender"
    assert run.status_code == 200
    assert run.json()["queued_count"] == 1
    assert service.run_calls == [(11, 5, [21])]
    assert service.closed is True


@pytest.mark.asyncio
async def test_outreach_run_requires_explicit_confirmation() -> None:
    service = FakeOutreachService()
    transport = httpx.ASGITransport(app=make_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/v1/crm/outreach", json={"brand_id": 5, "confirmed": False})

    assert response.status_code == 422
    assert service.run_calls == []


class Result:
    def __init__(self, values: list[object]) -> None:
        self.values = values

    def scalars(self) -> "Result":
        return self

    def all(self) -> list[object]:
        return self.values


def async_context(value: object) -> AsyncMock:
    context = AsyncMock()
    context.__aenter__.return_value = value
    return context


def verified_metadata(username: str, telegram_id: int) -> dict[str, object]:
    return {
        "telegram_verified_contacts": {
            "schema_version": 1,
            "contacts": [{
                "telegram_id": str(telegram_id),
                "username": username,
                "role": "personal",
                "status": "profile_verified",
                "verified_at": "2026-11-26T12:00:00+00:00",
                "verification": {"entity_type": "user", "session_count": 2},
                "evidence": [{"source_type": "channel_description", "score": 90, "role": "personal"}],
            }],
        },
    }


def outreach_session(rows: list[object], previous_messages: list[str] | None = None) -> tuple[AsyncMock, AsyncMock]:
    session = AsyncMock()
    session.get.return_value = brand()
    session.begin = MagicMock(return_value=async_context(None))
    session.execute.side_effect = [
        Result([sender()]),
        Result(rows),
        Result(previous_messages or []),
    ]
    db = AsyncMock()
    db.async_session = MagicMock(return_value=async_context(session))
    return db, session


@pytest.mark.asyncio
async def test_preview_requires_verified_telegram_and_blocks_outgoing_and_replies() -> None:
    def row(deal_id: int, account_id: int, username: str, metadata: dict[str, object] | None, outgoing: bool, replied: bool) -> tuple[object, ...]:
        return (
            SimpleNamespace(id=deal_id),
            SimpleNamespace(
                id=account_id,
                platform="INSTAGRAM",
                username=username,
                title=f"Автор {deal_id}",
                raw_metadata=metadata,
            ),
            outgoing,
            replied,
        )

    rows = [
        row(21, 31, "instagram_one", verified_metadata("verified_one", 1001), False, False),
        row(22, 32, "instagram_two", {"contacts": {"telegram_personal": ["unverified_two"]}}, False, False),
        row(23, 33, "instagram_three", verified_metadata("verified_three", 1003), True, False),
        row(24, 34, "instagram_four", verified_metadata("verified_four", 1004), False, True),
    ]
    db, session = outreach_session(rows, ["Старое Telegram-сообщение"])
    service = AutoOutreachService(db, Settings.model_construct(), generator=SimpleNamespace(generate=AsyncMock()))

    preview = await service.preview(11, 5)

    assert preview.total_deals == 4
    assert preview.eligible_count == 1
    assert preview.already_contacted_count == 2
    assert preview.unsupported_count == 1
    assert preview.accounts[0].login == "sender"
    assert [author.author_handle for author in preview.authors] == [
        "@verified_one",
        "@instagram_two",
        "@verified_three",
        "@verified_four",
    ]
    assert [author.eligible for author in preview.authors] == [True, False, False, False]
    assert preview.authors[1].unavailable_reason == "Нет подтверждённого Telegram"
    assert preview.authors[2].unavailable_reason == "Аутрич уже отправлен"
    assert preview.authors[3].unavailable_reason == "Автор уже ответил"

    sender_query = str(session.execute.await_args_list[0].args[0].compile(compile_kwargs={"literal_binds": True}))
    assert "sender_accounts.platform = 'telegram'" in sender_query
    assert "sender_accounts.provider = 'telethon'" in sender_query
    assert "sender_accounts.status = 'ok'" in sender_query
    assert "sender_accounts.rotation_enabled IS true" in sender_query


@pytest.mark.asyncio
async def test_queue_uses_verified_telegram_target_and_telethon_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = SimpleNamespace(id=21, user_id=11, stage=1)
    account = SimpleNamespace(
        id=31,
        username="instagram_author",
        raw_metadata=verified_metadata("verified_author", 1001),
    )
    session = AsyncMock()
    session.add = MagicMock()
    session.begin = MagicMock(return_value=async_context(None))
    session.get.side_effect = [deal, account]
    session.scalar.return_value = None
    db = AsyncMock()
    db.async_session = MagicMock(return_value=async_context(session))
    service = AutoOutreachService(db, Settings.model_construct(), generator=SimpleNamespace(generate=AsyncMock()))
    ensure_dialog = AsyncMock()
    sender_account = sender()
    ensure_thread = AsyncMock(return_value=(SimpleNamespace(), SimpleNamespace(), sender_account))
    record_outgoing = AsyncMock()
    monkeypatch.setattr(auto_outreach_module, "lock_user", AsyncMock())
    monkeypatch.setattr(auto_outreach_module, "ensure_dialog_can_be_created", ensure_dialog)
    monkeypatch.setattr(auto_outreach_module, "ensure_active_thread", ensure_thread)
    monkeypatch.setattr(auto_outreach_module, "record_outgoing_message", record_outgoing)

    result = await service._queue_candidate(11, candidate(), "Здравствуйте! Обсудим возможное сотрудничество?")

    assert result.status == "queued"
    assert result.sender_account_id == sender_account.id
    ensure_dialog.assert_awaited_once_with(session, 11, 31, "telegram")
    assert ensure_thread.await_args.kwargs["platform"] == "telegram"
    message = session.add.call_args.args[0]
    assert message.channel_type == "telegram"
    assert message.channel_target == "@verified_author"
    assert message.sender_instagram_account_id is None
    record_outgoing.assert_awaited_once()


@pytest.mark.asyncio
async def test_queue_rechecks_reply_or_outreach_before_assigning_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = SimpleNamespace(id=21, user_id=11, stage=1)
    account = SimpleNamespace(id=31, username="author", raw_metadata=verified_metadata("verified_author", 1001))
    session = AsyncMock()
    session.begin = MagicMock(return_value=async_context(None))
    session.get.side_effect = [deal, account]
    session.scalar.return_value = 901
    db = AsyncMock()
    db.async_session = MagicMock(return_value=async_context(session))
    service = AutoOutreachService(db, Settings.model_construct(), generator=SimpleNamespace(generate=AsyncMock()))
    ensure_thread = AsyncMock()
    monkeypatch.setattr(auto_outreach_module, "lock_user", AsyncMock())
    monkeypatch.setattr(auto_outreach_module, "ensure_active_thread", ensure_thread)

    result = await service._queue_candidate(11, candidate(), "Здравствуйте! Обсудим возможное сотрудничество?")

    assert result.status == "skipped"
    assert result.error == "Telegram-аутрич уже отправлен или автор уже ответил"
    ensure_thread.assert_not_awaited()
    duplicate_query = str(session.scalar.await_args.args[0].compile(compile_kwargs={"literal_binds": True}))
    assert "creator_messages.sender_type IN ('user', 'creator')" in duplicate_query
    assert "lower(creator_messages.channel_type) = 'telegram'" in duplicate_query


def test_generator_prompt_targets_telegram() -> None:
    prompt = OutreachMessageGenerator._system_prompt()
    assert "Telegram-сообщения" in prompt
    assert "Instagram" not in prompt
