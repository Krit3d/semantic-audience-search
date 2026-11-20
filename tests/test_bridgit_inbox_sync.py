from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.api.services.bridgit_client import BridgitAPIError, BridgitClient
from src.api.services.bridgit_inbox import (
    extract_inbox_threads,
    extract_thread,
    inbox_has_older,
    inbox_oldest_cursor,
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
                "is_sent_by_viewer": False,
            },
            {
                "item_id": "item-2",
                "item_type": "text",
                "user_id": 999,
                "timestamp": "1795000002000000",
                "text": "Наше сообщение",
                "is_sent_by_viewer": True,
            },
            {
                "item_id": "item-1",
                "item_type": "text",
                "user_id": 100,
                "timestamp": "1795000001000000",
                "text": "Первый ответ",
                "is_sent_by_viewer": False,
            },
        ],
    }


def public_payload(
    thread: dict[str, Any] | None = None,
    *,
    has_older: bool = False,
    oldest_cursor: Any | None = None,
) -> dict[str, Any]:
    return {
        "status": "success",
        "message": "success",
        "result": {
            "status": "success",
            "message": {
                "login": "sender",
                "result": {
                    "inbox": {
                        "threads": [thread] if thread is not None else [],
                        "has_older": has_older,
                        "oldest_cursor": oldest_cursor,
                    },
                },
            },
        },
    }


def make_settings() -> SimpleNamespace:
    return SimpleNamespace(
        bridgit_api_key="public-secret",
        bridgit_web_api_key=None,
        bridgit_web_cookie=None,
        bridgit_account_login=None,
        bridgit_base_url="https://bridgit.test/api/public/v3",
        bridgit_poll_interval_s=15,
        bridgit_http_timeout_s=30.0,
        bridgit_get_retries=0,
        bridgit_web_timeout_s=90.0,
    )


@pytest.fixture(autouse=True)
def known_accounts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        BridgitOutreachWorker,
        "_thread_has_known_account",
        AsyncMock(return_value=True),
    )


def test_thread_parser_keeps_author_and_own_messages() -> None:
    events = thread_incoming_events(make_thread(), "sender")
    assert [event["message_id"] for event in events] == [
        "bridgit:inbox:item-1",
        "bridgit:inbox:item-2",
        "bridgit:inbox:item-3",
    ]
    assert [event["text"] for event in events] == [
        "Первый ответ",
        "Наше сообщение",
        "Новый ответ",
    ]
    assert [event["direction"] for event in events] == ["inbound", "outbound", "inbound"]
    assert all(event["username"] == "author" for event in events)
    assert all(event["account_login"] == "sender" for event in events)
    assert events[0]["timestamp"] == "1795000001000000"


def test_thread_parser_extracts_media_link_and_shared_reel() -> None:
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
        {
            "item_id": "reel-1",
            "item_type": "xma_clip",
            "user_id": 100,
            "timestamp": "1795000006000000",
            "xma_clip": [{
                "header_title_text": "Reel автора",
                "target_url": "https://www.instagram.com/reel/example/",
            }],
        },
        {
            "item_id": "voice-1",
            "item_type": "voice_media",
            "user_id": 100,
            "timestamp": "1795000007000000",
            "voice_media": {"media": {"audio": {"audio_src": "https://cdn.example.com/voice.aac"}}},
        },
        {
            "item_id": "video-1",
            "item_type": "media",
            "user_id": 100,
            "timestamp": "1795000008000000",
            "media": {"video_versions": [{"url": "https://cdn.example.com/video.mp4"}]},
        },
    ]
    events = thread_incoming_events(thread, "sender")
    assert events[0]["media_url"] == "https://cdn.example.com/photo.jpg"
    assert events[0]["media_name"] == "photo.jpg"
    assert events[1]["text"] == "Ссылка\nhttps://example.com"
    assert events[2]["text"] == "Reel автора\nhttps://www.instagram.com/reel/example/"
    assert events[3]["media_url"] == "https://cdn.example.com/voice.aac"
    assert events[4]["media_url"] == "https://cdn.example.com/video.mp4"


def test_public_inbox_schema_and_pagination_metadata() -> None:
    payload = public_payload(make_thread(), has_older=True, oldest_cursor={"cursor": "older"})
    threads = extract_inbox_threads(payload)
    assert len(threads) == 1
    assert inbox_thread_cursor(threads[0]) == "item-3"
    assert inbox_has_older(payload) is True
    assert inbox_oldest_cursor(payload) == {"cursor": "older"}
    thread_payload = {
        "result": {"message": {"result": {"thread": make_thread()}}},
    }
    assert extract_thread(thread_payload)["thread_id"] == "thread-1"


@pytest.mark.asyncio
async def test_public_client_uses_documented_inbox_requests_and_thread_paths() -> None:
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/thread"):
            return httpx.Response(200, json={
                "status": "success",
                "result": {"message": {"result": {"thread": make_thread()}}},
            })
        return httpx.Response(200, json=public_payload(make_thread()))

    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport, base_url="https://bridgit.test/api/public/v3")
    client = BridgitClient("public-secret", client=http_client, get_retries=0)
    await client.get_direct_inbox("Sender")
    await client.get_direct_inbox("Sender", general=True, oldest_cursor={"cursor": "older"})
    await client.get_direct_requests("Sender")
    thread = await client.get_direct_thread("Sender", "thread-1")

    assert extract_thread(thread)["thread_id"] == "thread-1"
    assert [request.url.path for request in requests] == [
        "/api/public/v3/direct/inbox",
        "/api/public/v3/direct/inbox",
        "/api/public/v3/direct/requests",
        "/api/public/v3/direct/thread",
    ]
    assert requests[0].url.params["api_key"] == "public-secret"
    assert requests[0].url.params["login"] == "sender"
    assert requests[1].url.params["general"] == "1"
    assert requests[1].url.params["oldest_cursor"] == '{"cursor":"older"}'
    assert requests[3].url.params["thread_id"] == "thread-1"
    assert all("Cookie" not in request.headers for request in requests)
    await client.aclose()


@pytest.mark.asyncio
async def test_public_client_rejects_nested_direct_error() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
        "status": "success",
        "message": "success",
        "result": {"status": "error", "message": ""},
    }))
    http_client = httpx.AsyncClient(transport=transport, base_url="https://bridgit.test/api/public/v3")
    client = BridgitClient("public-secret", client=http_client, get_retries=0)
    with pytest.raises(BridgitAPIError, match="Direct returned an error"):
        await client.get_direct_inbox("sender")
    await client.aclose()


@pytest.mark.asyncio
async def test_public_client_retries_nested_direct_error(monkeypatch: pytest.MonkeyPatch) -> None:
    responses = [
        {"status": "success", "result": {"status": "error", "message": ""}},
        public_payload(make_thread()),
    ]
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=responses.pop(0)))
    http_client = httpx.AsyncClient(transport=transport, base_url="https://bridgit.test/api/public/v3")
    client = BridgitClient("public-secret", client=http_client, get_retries=1)
    backoff = AsyncMock()
    monkeypatch.setattr(client, "_backoff", backoff)

    payload = await client.get_direct_inbox("sender")

    assert extract_inbox_threads(payload)[0]["thread_id"] == "thread-1"
    backoff.assert_awaited_once_with(0)
    await client.aclose()


@pytest.mark.asyncio
async def test_worker_syncs_all_folders_and_routes_replies_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = BridgitOutreachWorker(MagicMock(), make_settings())
    client = SimpleNamespace(
        get_direct_inbox=AsyncMock(return_value=public_payload(make_thread())),
        get_direct_requests=AsyncMock(return_value=public_payload()),
        get_direct_thread=AsyncMock(),
        aclose=AsyncMock(),
    )
    worker._client = client
    process = AsyncMock()
    monkeypatch.setattr("src.workers.bridgit_outreach_worker.process_inbound_event", process)

    await worker._sync_account_inbox("sender")
    await worker._sync_account_inbox("sender")

    assert client.get_direct_inbox.await_count == 4
    assert client.get_direct_requests.await_count == 2
    client.get_direct_thread.assert_not_awaited()
    assert process.await_count == 3
    payloads = [call.args[1] for call in process.await_args_list]
    assert [payload["message_id"] for payload in payloads] == [
        "bridgit:inbox:item-1",
        "bridgit:inbox:item-2",
        "bridgit:inbox:item-3",
    ]
    assert all(call.args[0] is worker._session_factory for call in process.await_args_list)
    assert all(call.kwargs["allow_outgoing"] is True for call in process.await_args_list)
    await worker.stop()


@pytest.mark.asyncio
async def test_worker_paginates_all_pages_on_every_sync(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = BridgitOutreachWorker(MagicMock(), make_settings())
    client = SimpleNamespace(
        get_direct_inbox=AsyncMock(side_effect=[
            public_payload(make_thread(), has_older=True, oldest_cursor={"cursor": "older"}),
            public_payload(make_thread()),
            public_payload(make_thread(), has_older=True, oldest_cursor={"cursor": "older"}),
            public_payload(make_thread()),
        ]),
        aclose=AsyncMock(),
    )
    worker._client = client
    process = AsyncMock()
    monkeypatch.setattr("src.workers.bridgit_outreach_worker.process_inbound_event", process)

    await worker._sync_inbox_source("sender", "primary", False)
    await worker._sync_inbox_source("sender", "primary", False)

    assert client.get_direct_inbox.await_count == 4
    assert client.get_direct_inbox.await_args_list[0].kwargs["oldest_cursor"] is None
    assert client.get_direct_inbox.await_args_list[1].kwargs["oldest_cursor"] == {"cursor": "older"}
    assert client.get_direct_inbox.await_args_list[2].kwargs["oldest_cursor"] is None
    assert client.get_direct_inbox.await_args_list[3].kwargs["oldest_cursor"] == {"cursor": "older"}
    assert process.await_count == 3
    await worker.stop()


@pytest.mark.asyncio
async def test_worker_loads_full_thread_history_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = BridgitOutreachWorker(MagicMock(), make_settings())
    inbox_thread = make_thread()
    inbox_thread["has_older"] = True
    latest_thread = make_thread()
    latest_thread["has_older"] = True
    latest_thread["oldest_cursor"] = "older-messages"
    older_thread = make_thread()
    older_thread["has_older"] = False
    older_thread["items"] = [{
        "item_id": "item-0",
        "item_type": "text",
        "user_id": 100,
        "timestamp": "1795000000000000",
        "text": "Самое раннее сообщение",
        "is_sent_by_viewer": False,
    }]
    client = SimpleNamespace(
        get_direct_inbox=AsyncMock(return_value=public_payload(inbox_thread)),
        get_direct_thread=AsyncMock(side_effect=[
            {"result": {"message": {"result": {"thread": latest_thread}}}},
            {"result": {"message": {"result": {"thread": older_thread}}}},
        ]),
        aclose=AsyncMock(),
    )
    worker._client = client
    process = AsyncMock()
    monkeypatch.setattr("src.workers.bridgit_outreach_worker.process_inbound_event", process)

    await worker._sync_inbox_source("sender", "primary", False)
    await worker._sync_inbox_source("sender", "primary", False)

    assert client.get_direct_thread.await_count == 2
    assert client.get_direct_thread.await_args_list[0].kwargs["oldest_cursor"] is None
    assert client.get_direct_thread.await_args_list[1].kwargs["oldest_cursor"] == "older-messages"
    assert process.await_count == 4
    assert process.await_args_list[0].args[1]["message_id"] == "bridgit:inbox:item-0"
    await worker.stop()


@pytest.mark.asyncio
async def test_worker_uses_inbox_items_and_continues_when_full_thread_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = BridgitOutreachWorker(MagicMock(), make_settings())
    first_thread = make_thread()
    first_thread["has_older"] = True
    second_thread = make_thread()
    second_thread["thread_id"] = "thread-2"
    second_thread["has_older"] = True
    payload = public_payload(first_thread)
    threads = payload["result"]["message"]["result"]["inbox"]["threads"]
    threads.append(second_thread)
    full_second_thread = make_thread()
    full_second_thread["thread_id"] = "thread-2"
    full_second_thread["has_older"] = False
    client = SimpleNamespace(
        get_direct_inbox=AsyncMock(return_value=payload),
        get_direct_thread=AsyncMock(side_effect=[
            BridgitAPIError("Bridgit Direct returned an error"),
            {"result": {"message": {"result": {"thread": full_second_thread}}}},
        ]),
        aclose=AsyncMock(),
    )
    worker._client = client
    process = AsyncMock()
    monkeypatch.setattr("src.workers.bridgit_outreach_worker.process_inbound_event", process)

    await worker._sync_inbox_source("sender", "primary", False)

    assert client.get_direct_thread.await_count == 2
    assert process.await_count == 6
    await worker.stop()


@pytest.mark.asyncio
async def test_worker_skips_full_history_for_authors_outside_crm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = BridgitOutreachWorker(MagicMock(), make_settings())
    worker._thread_has_known_account = AsyncMock(return_value=False)
    inbox_thread = make_thread()
    inbox_thread["has_older"] = True
    client = SimpleNamespace(
        get_direct_inbox=AsyncMock(return_value=public_payload(inbox_thread)),
        get_direct_thread=AsyncMock(),
        aclose=AsyncMock(),
    )
    worker._client = client
    process = AsyncMock()
    monkeypatch.setattr("src.workers.bridgit_outreach_worker.process_inbound_event", process)

    await worker._sync_inbox_source("sender", "primary", False)

    client.get_direct_thread.assert_not_awaited()
    assert process.await_count == 3
    await worker.stop()
