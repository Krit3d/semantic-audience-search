from telethon.tl.types import Channel, Chat, User

from src.api.services.telegram_entity_classifier import TelegramEntityKind, classify_telethon_entity


def test_regular_user_is_the_only_messageable_contact() -> None:
    entity = User(id=101, first_name="Author", username="AuthorContact", access_hash=123)
    result = classify_telethon_entity(entity)
    assert result.kind is TelegramEntityKind.USER
    assert result.telegram_id == 101
    assert result.access_hash == 123
    assert result.username == "authorcontact"
    assert result.can_message is True


def test_bot_is_not_an_author_contact() -> None:
    result = classify_telethon_entity(User(id=102, first_name="Bot", bot=True))
    assert result.kind is TelegramEntityKind.BOT
    assert result.can_message is False


def test_deleted_user_is_not_messageable() -> None:
    result = classify_telethon_entity(User(id=103, first_name="Deleted", deleted=True))
    assert result.kind is TelegramEntityKind.DELETED
    assert result.can_message is False


def test_broadcast_channel_is_not_a_personal_contact() -> None:
    result = classify_telethon_entity(Channel(id=104, title="Channel", photo=None, date=None, broadcast=True))
    assert result.kind is TelegramEntityKind.CHANNEL
    assert result.can_message is False


def test_megagroup_and_legacy_chat_are_groups() -> None:
    megagroup = classify_telethon_entity(Channel(id=105, title="Group", photo=None, date=None, megagroup=True))
    legacy_chat = classify_telethon_entity(Chat(
        id=106, title="Chat", photo=None, participants_count=0, date=None, version=1,
    ))
    assert megagroup.kind is TelegramEntityKind.GROUP
    assert legacy_chat.kind is TelegramEntityKind.GROUP
    assert megagroup.can_message is False
    assert legacy_chat.can_message is False


def test_unknown_entity_fails_closed() -> None:
    result = classify_telethon_entity(object())
    assert result.kind is TelegramEntityKind.UNKNOWN
    assert result.can_message is False
