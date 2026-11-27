from src.api.services.contact_resolver import ContactResolver
from src.api.services.telegram_contact_metadata import (
    TELEGRAM_VERIFIED_KEY,
    get_verified_telegram_contacts,
    make_profile_verified_contact,
    metadata_envelope,
)


def _contact(user_id: int, username: str, role: str = "personal"):
    return make_profile_verified_contact(
        telegram_id=user_id,
        username=username,
        role=role,
        session_count=2,
        verified_at="2026-11-25T00:00:00+00:00",
        evidence=[{
            "source_type": "channel_about",
            "score": 90,
            "role": role,
            "channel_id": 10,
            "message_id": None,
        }],
    )


def test_only_strict_verified_contacts_enable_telegram() -> None:
    legacy = {"contacts": {"telegram_personal": ["unverified_user"]}}
    assert ContactResolver.resolve_channel_target(legacy, "author", "telegram") is None

    metadata = {
        **legacy,
        TELEGRAM_VERIFIED_KEY: metadata_envelope([_contact(20, "verified_user")], updated_at="2026-11-25T00:00:00+00:00"),
    }
    assert ContactResolver.resolve_channel_target(metadata, "author", "telegram") == "@verified_user"


def test_multiple_verified_contacts_are_preserved_and_personal_is_primary() -> None:
    envelope = metadata_envelope([
        _contact(30, "manager_user", "manager"),
        _contact(20, "personal_user", "personal"),
    ])
    contacts = get_verified_telegram_contacts({TELEGRAM_VERIFIED_KEY: envelope})
    assert [item["username"] for item in contacts] == ["personal_user", "manager_user"]


def test_weak_or_tampered_contact_fails_closed() -> None:
    contact = _contact(20, "verified_user")
    contact["verification"]["session_count"] = 1
    metadata = {TELEGRAM_VERIFIED_KEY: metadata_envelope([contact])}
    assert get_verified_telegram_contacts(metadata) == []


def test_verified_telegram_is_the_default_channel_before_email_and_instagram() -> None:
    metadata = {
        "contacts": {"advertising_emails": ["sales@example.com"]},
        TELEGRAM_VERIFIED_KEY: metadata_envelope([_contact(20, "verified_user")]),
    }
    resolution = ContactResolver.resolve(metadata, "instagram_author")
    assert resolution.channel_type == "telegram"
    assert resolution.channel_target == "@verified_user"
