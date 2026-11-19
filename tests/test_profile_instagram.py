from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.api.routers.crm.auth import update_crm_me
from src.api.schemas import CrmProfileUpdateRequest


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("@creator.name", "creator.name"),
        ("https://instagram.com/creator_name/", "creator_name"),
        ("www.instagram.com/creator.name", "creator.name"),
        ("", None),
        ("   ", None),
    ],
)
def test_instagram_username_normalization(raw: str, expected: str | None) -> None:
    assert CrmProfileUpdateRequest(instagram_username=raw).instagram_username == expected


@pytest.mark.parametrize("raw", ["invalid username", "https://example.com/user", "a" * 31])
def test_invalid_instagram_username_is_rejected(raw: str) -> None:
    with pytest.raises(ValidationError):
        CrmProfileUpdateRequest(instagram_username=raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+7 (912) 345-67-89", "+79123456789"),
        ("8 912 345-67-89", "+79123456789"),
        ("", None),
        ("   ", None),
    ],
)
def test_profile_phone_normalization(raw: str, expected: str | None) -> None:
    assert CrmProfileUpdateRequest(phone=raw).phone == expected


def test_invalid_profile_phone_is_rejected() -> None:
    with pytest.raises(ValidationError):
        CrmProfileUpdateRequest(phone="not-a-phone")


def test_profile_login_and_real_name_are_trimmed() -> None:
    payload = CrmProfileUpdateRequest(name="  owner  ", full_name="  Мария Иванова  ")
    assert payload.name == "owner"
    assert payload.full_name == "Мария Иванова"
    assert CrmProfileUpdateRequest(full_name="   ").full_name is None


@pytest.mark.asyncio
async def test_profile_update_saves_login_real_name_and_phone_without_clearing_instagram() -> None:
    user = SimpleNamespace(
        id=1,
        email="owner@example.com",
        name="Владелец",
        full_name=None,
        is_admin=False,
        instagram_username="owner_profile",
        billing_phone=None,
    )

    class Session:
        async def __aenter__(self) -> "Session":
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def get(self, _model: object, user_id: int) -> SimpleNamespace:
            assert user_id == 1
            return user

        async def commit(self) -> None:
            return None

    session = Session()
    db = SimpleNamespace(async_session=lambda: session)
    response = await update_crm_me(
        CrmProfileUpdateRequest(
            name="owner",
            full_name="Мария Иванова",
            phone="+7 999 888-77-66",
        ),
        user,
        db,
    )
    assert response.name == "owner"
    assert response.full_name == "Мария Иванова"
    assert response.phone == "+79998887766"
    assert response.instagram_username == "owner_profile"
    assert user.full_name == "Мария Иванова"
    assert user.billing_phone == "+79998887766"
