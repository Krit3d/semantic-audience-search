from datetime import datetime, timezone

import pytest

from src.api.instagram_schemas import InstagramAccountResponse
from src.api.services.instagram_account_cache import InstagramAccountCache
from src.api.services.instagram_accounts import InstagramAccountService
from src.db.models import UserInstagramAccount

NOW = datetime.now(timezone.utc)


def response(account_id: int = 7, status: str = "ok") -> InstagramAccountResponse:
    return InstagramAccountResponse(
        id=account_id,
        login="creator",
        brand_id=3,
        country="de",
        status=status,
        last_error_code=None,
        billing=None,
        promo=None,
        remote_status=status,
        action_required=None,
        stuck=False,
        created_at=NOW,
        updated_at=NOW,
    )


def test_cached_responses_are_defensive_copies() -> None:
    cache = InstagramAccountCache()
    cache.set_list(11, [response()])

    cached = cache.get_list(11)
    assert cached is not None
    cached[0].login = "changed"

    fresh = cache.get_list(11)
    assert fresh is not None
    assert fresh[0].login == "creator"


def test_cache_expires_at_ttl() -> None:
    now = [10.0]
    cache = InstagramAccountCache(ttl_s=5, clock=lambda: now[0])
    cache.set_account(11, response())

    now[0] = 14.99
    assert cache.get_account(11, 7) is not None
    now[0] = 15.0
    assert cache.get_account(11, 7) is None


@pytest.mark.parametrize("status", ["in_queue", "needcheck"])
def test_pending_authorization_is_never_cached(status: str) -> None:
    cache = InstagramAccountCache()
    cache.set_list(11, [response(status=status)])
    cache.set_account(11, response(status=status))

    assert cache.get_list(11) is None
    assert cache.get_account(11, 7) is None


def test_invalidation_is_scoped_by_user_and_covers_every_brand() -> None:
    cache = InstagramAccountCache()
    cache.set_list(11, [response()])
    cache.set_list(11, [response()], brand_id=3)
    cache.set_account(11, response(), brand_id=3)
    cache.set_list(12, [response(account_id=8)], brand_id=3)

    cache.invalidate_user(11)

    assert cache.get_list(11) is None
    assert cache.get_list(11, brand_id=3) is None
    assert cache.get_account(11, 7, brand_id=3) is None
    assert cache.get_list(12, brand_id=3) is not None


class FakeScalars:
    def __init__(self, accounts):
        self._accounts = accounts

    def all(self):
        return self._accounts


class FakeResult:
    def __init__(self, accounts):
        self._accounts = accounts

    def scalars(self):
        return FakeScalars(self._accounts)


class FakeSession:
    def __init__(self, accounts):
        self.accounts = accounts
        self.execute_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return None

    async def execute(self, stmt):
        self.execute_calls += 1
        return FakeResult(self.accounts)


class FakeDatabase:
    def __init__(self, accounts):
        self.session = FakeSession(accounts)
        self.session_calls = 0

    def async_session(self):
        self.session_calls += 1
        return self.session


@pytest.mark.asyncio
async def test_repeated_stable_list_read_skips_database() -> None:
    account = UserInstagramAccount(
        id=7,
        user_id=11,
        login="creator",
        normalized_login="creator",
        brand_id=3,
        country="de",
        status="ok",
        remote_status="ok",
        created_at=NOW,
        updated_at=NOW,
    )
    db = FakeDatabase([account])
    service = InstagramAccountService(db, object(), cache=InstagramAccountCache())

    first = await service.list_accounts(11)
    second = await service.list_accounts(11)

    assert first == second
    assert db.session_calls == 1
    assert db.session.execute_calls == 1
