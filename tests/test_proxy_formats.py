import pytest
from python_socks import ProxyType

from src.utils.proxy import build_telethon_proxy, normalize_proxy_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("192.0.2.10:8080", "socks5://192.0.2.10:8080"),
        ("192.0.2.10:8080:user:pass", "socks5://user:pass@192.0.2.10:8080"),
        ("user:pass@192.0.2.10:8080", "socks5://user:pass@192.0.2.10:8080"),
        ("[2001:db8::1]:8080:user:pass", "socks5://user:pass@[2001:db8::1]:8080"),
        ("socks5://user:pass@192.0.2.10:1080", "socks5://user:pass@192.0.2.10:1080"),
        ("http://192.0.2.10:8080", "http://192.0.2.10:8080"),
    ],
)
def test_proxy_url_formats_are_normalized(raw: str, expected: str) -> None:
    assert normalize_proxy_url(raw) == expected


def test_colon_credentials_build_socks5_proxy() -> None:
    proxy = build_telethon_proxy("192.0.2.10:8080:user:pass")
    assert proxy is not None
    assert proxy["proxy_type"] == ProxyType.SOCKS5
    assert proxy["rdns"] is True
    assert proxy["addr"] == "192.0.2.10"
    assert proxy["port"] == 8080
    assert proxy["username"] == "user"
    assert proxy["password"] == "pass"


@pytest.mark.parametrize("raw", ["", "not-a-proxy", "192.0.2.10", "192.0.2.10:port"])
def test_invalid_proxy_is_rejected(raw: str) -> None:
    if not raw:
        assert build_telethon_proxy(raw) is None
    else:
        with pytest.raises(ValueError):
            build_telethon_proxy(raw)


def test_thirty_schemeless_proxy_lines_are_accepted() -> None:
    lines = [f"192.0.2.{index}:8000:user:pass" for index in range(1, 31)]
    normalized = [normalize_proxy_url(line) for line in lines]
    assert len(normalized) == 30
    assert len(set(normalized)) == 30
    assert all(build_telethon_proxy(line) is not None for line in normalized)
