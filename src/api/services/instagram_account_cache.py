import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Any

from src.api.instagram_schemas import InstagramAccountResponse

_PENDING_STATUSES = {"in_queue", "needcheck"}


class InstagramAccountCache:
    """Short-lived response cache; PostgreSQL remains the source of truth."""

    def __init__(
        self,
        ttl_s: float = 5.0,
        max_entries: int = 512,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_s = ttl_s
        self._max_entries = max_entries
        self._clock = clock
        self._entries: OrderedDict[Hashable, tuple[float, Any]] = OrderedDict()

    def get_list(self, user_id: int, brand_id: int | None = None) -> list[InstagramAccountResponse] | None:
        value = self._get(("list", user_id, brand_id))
        if value is None:
            return None
        return [item.model_copy(deep=True) for item in value]

    def set_list(
        self,
        user_id: int,
        responses: list[InstagramAccountResponse],
        brand_id: int | None = None,
    ) -> None:
        if any(response.status in _PENDING_STATUSES for response in responses):
            return
        self._set(
            ("list", user_id, brand_id),
            tuple(response.model_copy(deep=True) for response in responses),
        )

    def get_account(
        self,
        user_id: int,
        account_id: int,
        brand_id: int | None = None,
    ) -> InstagramAccountResponse | None:
        value = self._get(("account", user_id, brand_id, account_id))
        return value.model_copy(deep=True) if value is not None else None

    def set_account(
        self,
        user_id: int,
        response: InstagramAccountResponse,
        brand_id: int | None = None,
    ) -> None:
        if response.status in _PENDING_STATUSES:
            return
        self._set(
            ("account", user_id, brand_id, response.id),
            response.model_copy(deep=True),
        )

    def invalidate_user(self, user_id: int) -> None:
        for key in tuple(self._entries):
            if key[1] == user_id:
                self._entries.pop(key, None)

    def _get(self, key: Hashable) -> Any | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at <= self._clock():
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        return value

    def _set(self, key: Hashable, value: Any) -> None:
        if self._ttl_s <= 0:
            return
        self._entries[key] = (self._clock() + self._ttl_s, value)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
