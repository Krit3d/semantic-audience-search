from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.api.schemas import SearchResponse
from src.api.services.search.retriever import VectorRetriever
from src.api.services.search.similar_cache import SimilarResponseCache


@pytest.mark.asyncio
async def test_similar_candidates_use_equal_weight_author_centroids_without_embedding_api():
    qdrant = MagicMock()
    qdrant.initialized = True
    qdrant.collection_name = "social_posts"
    qdrant.generate_dense_embedding = AsyncMock()
    qdrant.client = AsyncMock()
    qdrant.client.scroll.return_value = (
        [
            SimpleNamespace(payload={"account_id": 1}, vector={"text": [1.0, 0.0]}),
            SimpleNamespace(payload={"account_id": 1}, vector={"text": [1.0, 0.0]}),
            SimpleNamespace(payload={"account_id": 2}, vector={"text": [0.0, 1.0]}),
        ],
        None,
    )
    qdrant.client.query_points.return_value = SimpleNamespace(
        points=[SimpleNamespace(payload={"account_id": 3}, score=0.9)]
    )
    retriever = VectorRetriever(qdrant)

    result = await retriever.retrieve_similar_author_candidates({1, 2}, limit=20)

    query = qdrant.client.query_points.await_args.kwargs["query"]
    assert query == pytest.approx([2 ** -0.5, 2 ** -0.5])
    qdrant.generate_dense_embedding.assert_not_awaited()
    assert list(result) == [3]
    assert result[3].post_scores == [0.9]
    query_filter = qdrant.client.query_points.await_args.kwargs["query_filter"]
    assert query_filter.must_not[0].match.any == [1, 2]


@pytest.mark.asyncio
async def test_similar_candidates_return_empty_when_seed_vectors_are_missing():
    qdrant = MagicMock()
    qdrant.initialized = True
    qdrant.collection_name = "social_posts"
    qdrant.client = AsyncMock()
    qdrant.client.scroll.return_value = ([], None)
    retriever = VectorRetriever(qdrant)

    assert await retriever.retrieve_similar_author_candidates({1}) == {}
    qdrant.client.query_points.assert_not_awaited()


def test_similar_cache_is_ordered_by_composition_and_returns_independent_copies():
    cache = SimilarResponseCache()
    original = SearchResponse(items=[], total=0, message="cached")
    cache.set(7, {2, 1}, 20, original)

    first = cache.get(7, {1, 2}, 20)
    assert first is not None
    first.message = "changed"
    second = cache.get(7, {1, 2}, 20)
    assert second is not None
    assert second.message == "cached"
    assert cache.get(8, {1, 2}, 20) is None
    assert cache.get(7, {1, 2, 3}, 20) is None


def test_similar_cache_expires_entries():
    now = [10.0]
    cache = SimilarResponseCache(ttl_seconds=5.0, clock=lambda: now[0])
    cache.set(7, {1}, 20, SearchResponse(items=[], total=0))
    now[0] = 14.9
    assert cache.get(7, {1}, 20) is not None
    now[0] = 15.0
    assert cache.get(7, {1}, 20) is None
