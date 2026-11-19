from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.api.services.bridgit_client import BridgitAPIError, BridgitClient
from src.api.services.bridgit_inbox import (
    extract_inbox_threads,
    inbox_thread_cursor,
    thread_incoming_events,
)
from src.workers.bridgit_outreach_worker import BridgitOutreachWorker


def make_thread() -> dict[str, Any]:
    return {
        "thread_id": "thread-1",
        "newest_cursor": "item-3",
        "users": [{"pk": 100, "username": "Author"}],
        "items": [
            {
                "item_id": "item-3",
                "item_type": "text",
                "user_id": 100,
                "timestamp": "1795000003000000",
                "text": "Новый ответ",
            },
            {
                "item_id": "item-2",
                "item_type": "text",
                "user_id": 999,
                "timestamp": "1795000002000000",
                "text": "Наше сообщение",
            },
            {
                "item_id": "item-1",
                "item_type": "text",
                "user_id": 100,
                "timestamp": "1795000001000000",
                "text": "Первый ответ",
            },
        ],
    }


def test_thread_parser_keeps_only_incoming_messages() -> None:
    events = thread_incoming_events(make_thread(), "sender")
    assert [event["message_id"] for event in events] == [
        "bridgit:inbox:item-1",
        "bridgit:inbox:item-3",
    ]
    assert [event["text"] for event in events] == ["Первый ответ", "Новый ответ"]
    assert all(event["username"] == "author" for event in events)
    assert all(event["account_login"] == "sender" for event in events)
    assert events[0]["timestamp"] == "1795000001000000"


def test_thread_parser_extracts_media_and_link() -> None:
    thread = make_thread()
    thread["items"] = [
        {
            "item_id": "media-1",
            "item_type": "media",
            "user_id": 100,
            "timestamp": "1795000004000000",
            "media": {"image_versions2": {"candidates": [{"url": "https://cdn.example.com/photo.jpg"}]}},
        },
        {
            "item_id": "link-1",
            "item_type": "link",
            "user_id": 100,
            "timestamp": "1795000005000000",
            "link": {"text": "Ссылка", "link_context": {"link_url": "https://example.com"}},
        },
    ]
    events = thread_incoming_events(thread, "sender")
    assert events[0]["media_url"] == "https://cdn.example.com/photo.jpg"
    assert events[0]["media_name"] == "photo.jpg"
    assert events[1]["text"] == "Ссылка\nhttps://example.com"


def test_inbox_threads_and_cursor_use_actual_web_schema() -> None:
    payload = {"status": "success", "data": {"threads": [make_thread()]}}
    threads = extract_inbox_threads(payload)
    assert len(threads) == 1
    assert inbox_thread_cursor(threads[0]) == "item-3"


@pytest.mark.asyncio
async def test_web_client_uses_separate_credentials_and_actual_paths() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/direct/v3/web":
            return httpx.Response(200, json={"status": "success", "data": [], "hash": "hash-1"})
        return httpx.Response(200, json={"status": "success", "data": {"thread": make_thread()}})

    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport, base_url="https://bridgit.test/api/public/v3")
    client = BridgitClient(
        "public-secret",
        client=http_client,
        web_api_key="web-secret",
        web_cookie="brdgt=session",
    )
    inbox = await client.get_direct_web_inbox("Sender")
    thread = await client.get_direct_web_thread("Sender", "thread-1")
    assert inbox["hash"] == "hash-1"
    assert thread["data"]["thread"]["thread_id"] == "thread-1"
    assert [request.url.path for request in requests] == [
        "/api/direct/v3/web",
        "/api/direct/v3/thread",
    ]
    assert requests[0].content == b"api_key=web-secret&login=sender"
    assert not requests[0].url.query
    assert requests[1].url.params["api_key"] == "web-secret"
    assert requests[1].url.params["thread"] == "thread-1"
    assert all(request.headers["Cookie"] == "brdgt=session" for request in requests)
    await client.aclose()


@pytest.mark.asyncio
async def test_web_client_requires_separate_configuration() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(500))
    http_client = httpx.AsyncClient(transport=transport, base_url="https://bridgit.test/api/public/v3")
    client = BridgitClient("public-secret", client=http_client)
    with pytest.raises(BridgitAPIError) as error:
        await client.get_direct_web_inbox("sender")
    assert error.value.status_code == 503
    await client.aclose()


@pytest.mark.asyncio
async def test_worker_fetches_changed_threads_once_and_routes_replies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = SimpleNamespace(
        bridgit_api_key="public-secret",
        bridgit_web_api_key="web-secret",
        bridgit_web_cookie="brdgt=session",
        bridgit_account_login=None,
        bridgit_base_url="https://bridgit.test/api/public/v3",
        bridgit_poll_interval_s=15,
        bridgit_http_timeout_s=30.0,
        bridgit_get_retries=3,
        bridgit_web_timeout_s=90.0,
    )
    worker = BridgitOutreachWorker(MagicMock(), settings)
    client = SimpleNamespace(
        get_direct_web_inbox=AsyncMock(return_value={
            "status": "success",
            "hash": "hash-1",
            "data": {"threads": [make_thread()]},
        }),
        get_direct_web_thread=AsyncMock(return_value={
            "status": "success",
            "data": {"thread": make_thread()},
        }),
        aclose=AsyncMock(),
    )
    worker._client = client
    process = AsyncMock()
    monkeypatch.setattr("src.workers.bridgit_outreach_worker.process_inbound_event", process)

    await worker._sync_account_inbox("sender")
    await worker._sync_account_inbox("sender")

    assert client.get_direct_web_inbox.await_count == 2
    client.get_direct_web_thread.assert_awaited_once_with("sender", "thread-1")
    assert process.await_count == 2
    payloads = [call.args[1] for call in process.await_args_list]
    assert [payload["message_id"] for payload in payloads] == [
        "bridgit:inbox:item-1",
        "bridgit:inbox:item-3",
    ]
    assert all(call.args[0] is worker._session_factory for call in process.await_args_list)
    await worker.stop()
