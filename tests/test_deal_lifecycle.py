import os
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select

from src.api.main import app
from src.config.config import load_settings
from src.db.database import Database
from src.db.models import Account, CreatorMessage, Deal, DealActivity, DealTask, User, UserShortlist
from src.utils.security import create_access_token, hash_password

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL,
    reason="TEST_DATABASE_URL is not set; deal lifecycle tests require a real PostgreSQL database",
)


@pytest.fixture
def db() -> Database:
    return Database(TEST_DATABASE_URL)


@pytest.fixture
def api_client(db: Database) -> httpx.AsyncClient:
    app.state.db = db
    app.state.settings = load_settings()
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://deals.test")


@pytest_asyncio.fixture
async def scenario(db: Database) -> AsyncIterator[dict[str, int]]:
    marker = uuid.uuid4().hex[:12]
    async with db.async_session() as session:
        user = User(
            email=f"deal-lifecycle-{marker}@example.invalid",
            name=f"Deal Lifecycle {marker}",
            password_hash=hash_password(uuid.uuid4().hex),
        )
        account = Account(
            platform="TELEGRAM",
            platform_id=f"deal-lifecycle-{marker}",
            username=f"deal_lifecycle_{marker}",
            title=f"Deal Lifecycle Account {marker}",
        )
        session.add(user)
        session.add(account)
        await session.flush()
        session.add(UserShortlist(user_id=user.id, account_id=account.id, status="Свободен", source="search"))
        await session.commit()
        await session.refresh(user)
        await session.refresh(account)
        ids = {"user_id": user.id, "account_id": account.id}
    yield ids
    async with db.async_session() as session:
        await session.execute(delete(User).where(User.id == ids["user_id"]))
        await session.execute(delete(Account).where(Account.id == ids["account_id"]))
        await session.commit()


def _auth(user_id: int, email: str) -> dict[str, str]:
    token = create_access_token({"sub": email, "user_id": user_id}, app.state.settings.secret_key)
    return {"Authorization": f"Bearer {token}"}


async def _create_deal(client: httpx.AsyncClient, headers: dict[str, str], account_id: int, title: str, message: str) -> dict:
    response = await client.post(
        "/api/v1/crm/deals",
        headers=headers,
        json={
            "account_id": str(account_id),
            "title": title,
            "budget": 0,
            "type": "Пост",
            "initial_message": message,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_multiple_deals_for_one_author_have_independent_stages(
    db: Database,
    api_client: httpx.AsyncClient,
    scenario: dict[str, int],
) -> None:
    email = f"deal-lifecycle-{scenario['user_id']}@example.invalid"
    async with db.async_session() as session:
        user = await session.get(User, scenario["user_id"])
        assert user is not None
        email = user.email
    headers = _auth(scenario["user_id"], email)
    async with api_client as client:
        first = await _create_deal(client, headers, scenario["account_id"], "Первая сделка", "Первое сообщение")
        second = await _create_deal(client, headers, scenario["account_id"], "Вторая сделка", "Второе сообщение")
        assert first["id"] != second["id"]
        assert first["account_id"] == second["account_id"] == str(scenario["account_id"])
        response = await client.patch(
            f"/api/v1/crm/deals/{first['id']}",
            headers=headers,
            json={"stage": 3},
        )
        assert response.status_code == 200, response.text
        assert response.json()["stage"] == 3
        response = await client.get(f"/api/v1/crm/deals/{second['id']}", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["stage"] == 1
        first_messages = await client.get(f"/api/v1/crm/deals/{first['id']}/messages", headers=headers)
        second_messages = await client.get(f"/api/v1/crm/deals/{second['id']}/messages", headers=headers)
        assert [item["text"] for item in first_messages.json()] == ["Первое сообщение"]
        assert [item["text"] for item in second_messages.json()] == ["Второе сообщение"]


@pytest.mark.asyncio
async def test_delete_one_deal_preserves_author_shortlist_other_deal_and_messages(
    db: Database,
    api_client: httpx.AsyncClient,
    scenario: dict[str, int],
) -> None:
    async with db.async_session() as session:
        user = await session.get(User, scenario["user_id"])
        assert user is not None
        email = user.email
    headers = _auth(scenario["user_id"], email)
    async with api_client as client:
        first = await _create_deal(client, headers, scenario["account_id"], "Удаляемая сделка", "Сохранённое сообщение")
        second = await _create_deal(client, headers, scenario["account_id"], "Остающаяся сделка", "Связанное сообщение")
        async with db.async_session() as session:
            session.add(DealTask(user_id=scenario["user_id"], deal_id=first["id"], title="Задача удаляемой сделки"))
            session.add(DealActivity(
                event_key=f"delete-deal-{uuid.uuid4().hex}",
                user_id=scenario["user_id"],
                deal_id=first["id"],
                message_id=first["last_message"]["id"],
                event_type="message",
            ))
            await session.commit()
        response = await client.delete(f"/api/v1/crm/deals/{first['id']}", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json() == {"status": "deleted", "deal_id": first["id"]}
        response = await client.get(f"/api/v1/crm/deals/{first['id']}", headers=headers)
        assert response.status_code == 404
        response = await client.get(f"/api/v1/crm/deals/{second['id']}", headers=headers)
        assert response.status_code == 200, response.text
    async with db.async_session() as session:
        account = await session.get(Account, scenario["account_id"])
        assert account is not None
        shortlist = await session.get(UserShortlist, (scenario["user_id"], scenario["account_id"]))
        assert shortlist is not None
        deals = list((await session.execute(select(Deal).where(Deal.user_id == scenario["user_id"]))).scalars().all())
        assert [deal.id for deal in deals] == [second["id"]]
        detached = await session.get(CreatorMessage, first["last_message"]["id"])
        assert detached is not None
        assert detached.deal_id is None
        linked = await session.get(CreatorMessage, second["last_message"]["id"])
        assert linked is not None
        assert linked.deal_id == second["id"]
        activities = await session.scalar(select(func.count(DealActivity.id)).where(DealActivity.deal_id == first["id"]))
        tasks = await session.scalar(select(func.count(DealTask.id)).where(DealTask.deal_id == first["id"]))
        assert activities == 0
        assert tasks == 0


@pytest.mark.asyncio
async def test_repeated_shortlist_export_does_not_duplicate_author(
    db: Database,
    api_client: httpx.AsyncClient,
    scenario: dict[str, int],
) -> None:
    async with db.async_session() as session:
        user = await session.get(User, scenario["user_id"])
        assert user is not None
        email = user.email
    headers = _auth(scenario["user_id"], email)
    async with api_client as client:
        for _ in range(2):
            response = await client.post(
                "/api/v1/crm/shortlist",
                headers=headers,
                json={"account_ids": [str(scenario["account_id"])]},
            )
            assert response.status_code == 200, response.text
        response = await client.get("/api/v1/crm/shortlist", headers=headers)
        assert response.status_code == 200, response.text
        matches = [item for item in response.json() if item["account_id"] == str(scenario["account_id"])]
        assert len(matches) == 1


@pytest.mark.asyncio
async def test_repeat_deal_builds_linked_history_with_fresh_terms(
    db: Database,
    api_client: httpx.AsyncClient,
    scenario: dict[str, int],
) -> None:
    async with db.async_session() as session:
        user = await session.get(User, scenario["user_id"])
        assert user is not None
        email = user.email
    headers = _auth(scenario["user_id"], email)
    async with api_client as client:
        source = await _create_deal(client, headers, scenario["account_id"], "Исходная сделка", "Первое сообщение")
        response = await client.patch(
            f"/api/v1/crm/deals/{source['id']}",
            headers=headers,
            json={"brand_name": "Тестовый бренд", "budget": 5000, "terms": "Исходные условия"},
        )
        assert response.status_code == 200, response.text
        response = await client.post(f"/api/v1/crm/deals/{source['id']}/repeat", headers=headers)
        assert response.status_code == 409
        response = await client.patch(f"/api/v1/crm/deals/{source['id']}", headers=headers, json={"stage": 6})
        assert response.status_code == 200, response.text
        response = await client.post(f"/api/v1/crm/deals/{source['id']}/repeat", headers=headers)
        assert response.status_code == 200, response.text
        repeated = response.json()
        assert repeated["parent_deal_id"] == source["id"]
        assert repeated["account_id"] == str(scenario["account_id"])
        assert repeated["brand_name"] == "Тестовый бренд"
        assert repeated["stage"] == 3
        assert repeated["budget"] == 0
        assert repeated["terms"] is None
        assert repeated["pub_date"] is None
        response = await client.patch(f"/api/v1/crm/deals/{repeated['id']}", headers=headers, json={"stage": 6})
        assert response.status_code == 200, response.text
        response = await client.post(f"/api/v1/crm/deals/{repeated['id']}/repeat", headers=headers)
        assert response.status_code == 200, response.text
        following = response.json()
        assert following["parent_deal_id"] == repeated["id"]
        response = await client.get("/api/v1/crm/deals", headers=headers)
        assert response.status_code == 200, response.text
        history = {item["id"]: item["parent_deal_id"] for item in response.json()}
        assert history[repeated["id"]] == source["id"]
        assert history[following["id"]] == repeated["id"]


@pytest.mark.asyncio
async def test_delete_last_deal_restores_author_to_shortlist(
    db: Database,
    api_client: httpx.AsyncClient,
    scenario: dict[str, int],
) -> None:
    async with db.async_session() as session:
        user = await session.get(User, scenario["user_id"])
        assert user is not None
        email = user.email
    headers = _auth(scenario["user_id"], email)
    async with api_client as client:
        deal = await _create_deal(client, headers, scenario["account_id"], "Единственная сделка", "Сообщение")
        response = await client.delete(f"/api/v1/crm/shortlist/{scenario['account_id']}", headers=headers)
        assert response.status_code == 200, response.text
        response = await client.delete(f"/api/v1/crm/deals/{deal['id']}", headers=headers)
        assert response.status_code == 200, response.text
        response = await client.get("/api/v1/crm/shortlist", headers=headers)
        assert response.status_code == 200, response.text
        matches = [item for item in response.json() if item["account_id"] == str(scenario["account_id"])]
        assert len(matches) == 1
    async with db.async_session() as session:
        assert await session.get(Account, scenario["account_id"]) is not None
        assert await session.get(CreatorMessage, deal["last_message"]["id"]) is not None
        shortlist = await session.get(UserShortlist, (scenario["user_id"], scenario["account_id"]))
        assert shortlist is not None and shortlist.is_shortlisted is True


@pytest.mark.asyncio
async def test_verified_telegram_bulk_move_is_idempotent_and_sends_nothing(
    db: Database,
    api_client: httpx.AsyncClient,
    scenario: dict[str, int],
) -> None:
    from src.api.services.telegram_contact_metadata import make_profile_verified_contact, metadata_envelope

    contact = make_profile_verified_contact(
        telegram_id=123456,
        username="verified_author_contact",
        role="direct",
        session_count=2,
        evidence=[{"source_type": "instagram_biography", "score": 90, "role": "direct"}],
    )
    async with db.async_session() as session:
        account = await session.get(Account, scenario["account_id"])
        assert account is not None
        account.platform = "INSTAGRAM"
        account.status = "verified"
        account.raw_metadata = {"telegram_verified_contacts": metadata_envelope([contact])}
        user = await session.get(User, scenario["user_id"])
        assert user is not None
        user.is_admin = True
        email = user.email
        await session.commit()
    headers = _auth(scenario["user_id"], email)

    async with api_client as client:
        first = await client.post(
            "/api/v1/crm/deals/from-verified-telegram", headers=headers, json={"brand_id": None},
        )
        second = await client.post(
            "/api/v1/crm/deals/from-verified-telegram", headers=headers, json={"brand_id": None},
        )

    assert first.status_code == 200, first.text
    assert first.json()["created_count"] == 1
    assert second.status_code == 200, second.text
    assert second.json()["created_count"] == 0
    assert second.json()["skipped_count"] == 1
    async with api_client as client:
        restored = await client.post("/api/v1/crm/shortlist/from-verified-telegram", headers=headers)
        repeated = await client.post("/api/v1/crm/shortlist/from-verified-telegram", headers=headers)
    assert restored.status_code == 200 and restored.json()["moved_count"] == 1
    assert repeated.status_code == 200 and repeated.json()["skipped_count"] == 1
    async with db.async_session() as session:
        deals = list((await session.execute(select(Deal).where(Deal.user_id == scenario["user_id"]))).scalars().all())
        assert len(deals) == 1 and deals[0].stage == 1
        messages = await session.scalar(select(func.count(CreatorMessage.id)).where(CreatorMessage.user_id == scenario["user_id"]))
        assert messages == 0
        shortlist = await session.get(UserShortlist, (scenario["user_id"], scenario["account_id"]))
        assert shortlist is not None and shortlist.is_shortlisted is True


@pytest.mark.asyncio
async def test_primary_contact_bulk_move_to_shortlist_is_idempotent_and_sends_nothing(
    db: Database,
    api_client: httpx.AsyncClient,
    scenario: dict[str, int],
) -> None:
    async with db.async_session() as session:
        user = await session.get(User, scenario["user_id"])
        assert user is not None
        user.is_admin = True
        email = user.email
        await session.commit()
    headers = _auth(scenario["user_id"], email)

    async with api_client as client:
        deal = await _create_deal(client, headers, scenario["account_id"], "Перенос в шорт-лист", "")
        first = await client.post("/api/v1/crm/deals/primary-contact/to-shortlist", headers=headers)
        second = await client.post("/api/v1/crm/deals/primary-contact/to-shortlist", headers=headers)

    assert first.status_code == 200, first.text
    assert first.json() == {"total": 1, "created_count": 0, "moved_count": 1, "skipped_count": 0}
    assert second.status_code == 200, second.text
    assert second.json()["moved_count"] == 0
    async with db.async_session() as session:
        moved_deal = await session.get(Deal, deal["id"])
        assert moved_deal is not None and moved_deal.stage == 7
        messages = await session.scalar(select(func.count(CreatorMessage.id)).where(CreatorMessage.user_id == scenario["user_id"]))
        assert messages == 0
        shortlist = await session.get(UserShortlist, (scenario["user_id"], scenario["account_id"]))
        assert shortlist is not None and shortlist.is_shortlisted is True


@pytest.mark.asyncio
async def test_bulk_primary_contact_routes_reject_non_admin(
    db: Database,
    api_client: httpx.AsyncClient,
    scenario: dict[str, int],
) -> None:
    async with db.async_session() as session:
        user = await session.get(User, scenario["user_id"])
        assert user is not None and not user.is_admin
        email = user.email
    headers = _auth(scenario["user_id"], email)

    async with api_client as client:
        for route in ("from-shortlist", "from-verified-telegram", "primary-contact/to-shortlist"):
            response = await client.post(
                f"/api/v1/crm/deals/{route}", headers=headers, json={"brand_id": None},
            )
            assert response.status_code == 403, response.text
        shortlist_response = await client.post(
            "/api/v1/crm/shortlist/from-verified-telegram", headers=headers,
        )
        assert shortlist_response.status_code == 403, shortlist_response.text

    async with db.async_session() as session:
        count = await session.scalar(select(func.count(Deal.id)).where(Deal.user_id == scenario["user_id"]))
        assert count == 0
