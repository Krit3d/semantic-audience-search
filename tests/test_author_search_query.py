import pytest

from src.api.routers.crm.creators import _short_search_query


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("мотоциклы путешествия по россии", "мотоциклы путешествия"),
        ("  уход   за кожей  ", "уход за"),
        ("одно слово", "одно слово"),
        ("", None),
        (None, None),
    ],
)
def test_short_search_query(raw, expected):
    assert _short_search_query(raw) == expected
