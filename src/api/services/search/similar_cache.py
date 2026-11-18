import time
from collections import OrderedDict
from collections.abc import Callable

from src.api.schemas import SearchResponse


class SimilarResponseCache:

    def __init__(
        self,
        ttl_seconds: float = 900.0,
        max_size: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_size = max_size
        self._clock = clock
        self._values: OrderedDict[tuple[int, tuple[int, ...], int], tuple[float, SearchResponse]] = OrderedDict()

    def get(self, user_id: int, seed_ids: set[int], limit: int) -> SearchResponse | None:
        key = (user_id, tuple(sorted(seed_ids)), limit)
        entry = self._values.get(key)
        if entry is None:
            return None
        created_at, response = entry
        if self._clock() - created_at >= self._ttl_seconds:
            del self._values[key]
            return None
        self._values.move_to_end(key)
        return response.model_copy(deep=True)

    def set(self, user_id: int, seed_ids: set[int], limit: int, response: SearchResponse) -> None:
        key = (user_id, tuple(sorted(seed_ids)), limit)
        self._values[key] = (self._clock(), response.model_copy(deep=True))
        self._values.move_to_end(key)
        while len(self._values) > self._max_size:
            self._values.popitem(last=False)

    def clear(self) -> None:
        self._values.clear()
