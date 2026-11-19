from typing import Any
from urllib.parse import urlsplit


def extract_inbox_threads(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = payload.get("data")
    if not isinstance(data, dict):
        return []
    threads = data.get("threads")
    if not isinstance(threads, list):
        return []
    return [thread for thread in threads if isinstance(thread, dict)]


def extract_thread(payload: dict[str, Any]) -> dict[str, Any] | None:
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    thread = data.get("thread")
    return thread if isinstance(thread, dict) else None


def inbox_thread_cursor(thread: dict[str, Any]) -> str | None:
    cursor = thread.get("newest_cursor")
    if isinstance(cursor, (str, int)) and not isinstance(cursor, bool) and str(cursor):
        return str(cursor)
    items = thread.get("items")
    if isinstance(items, list) and items and isinstance(items[0], dict):
        item_id = items[0].get("item_id") or items[0].get("id")
        if isinstance(item_id, (str, int)) and not isinstance(item_id, bool):
            return str(item_id)
    return None


def _clean_login(value: Any) -> str:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return ""
    return str(value).strip().lstrip("@").lower()


def _participant_users(thread: dict[str, Any]) -> dict[str, str]:
    users = thread.get("users")
    if not isinstance(users, list):
        return {}
    result: dict[str, str] = {}
    for user in users:
        if not isinstance(user, dict):
            continue
        user_id = user.get("pk") or user.get("id") or user.get("user_id")
        username = _clean_login(user.get("username"))
        if user_id is not None and username:
            result[str(user_id)] = username
    return result


def _media_url(item: dict[str, Any], item_type: str) -> str | None:
    media = item.get(item_type)
    if not isinstance(media, dict):
        return None
    image_versions = media.get("image_versions2")
    if not isinstance(image_versions, dict):
        return None
    candidates = image_versions.get("candidates")
    if not isinstance(candidates, list):
        return None
    for candidate in candidates:
        if isinstance(candidate, dict) and isinstance(candidate.get("url"), str):
            return candidate["url"]
    return None


def _message_text(item: dict[str, Any], item_type: str, has_media: bool) -> str | None:
    text = item.get("text")
    if not isinstance(text, str):
        typed_value = item.get(item_type)
        text = typed_value if isinstance(typed_value, str) else None
    if item_type == "link":
        link = item.get("link")
        if isinstance(link, dict):
            link_text = link.get("text")
            if isinstance(link_text, str):
                text = link_text
            link_context = link.get("link_context")
            if isinstance(link_context, dict) and isinstance(link_context.get("link_url"), str):
                url = link_context["link_url"]
                text = f"{text}\n{url}" if text else url
    if text is not None and text.strip():
        return text.strip()
    if item_type == "raven_media" and item.get("view_mode") == "replayable" and not has_media:
        return "Это сообщение недоступно"
    return None


def thread_incoming_events(
    thread: dict[str, Any],
    account_login: str,
) -> list[dict[str, Any]]:
    normalized_account = _clean_login(account_login)
    participants = _participant_users(thread)
    items = thread.get("items")
    if not isinstance(items, list):
        return []
    events: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_id = item.get("item_id") or item.get("id")
        if not isinstance(item_id, (str, int)) or isinstance(item_id, bool) or not str(item_id):
            continue
        user_id = item.get("user_id") or item.get("sender_id") or item.get("author_id")
        username = participants.get(str(user_id)) if user_id is not None else ""
        if not username:
            username = _clean_login(item.get("username") or item.get("sender"))
        if not username or username == normalized_account:
            continue
        item_type = str(item.get("item_type") or "text")
        media_url = _media_url(item, item_type)
        text = _message_text(item, item_type, media_url is not None)
        if text is None and media_url is None:
            continue
        event: dict[str, Any] = {
            "message_id": f"bridgit:inbox:{item_id}",
            "username": username,
            "account_login": normalized_account,
            "text": text,
        }
        if media_url:
            event["media_url"] = media_url
            event["media_name"] = urlsplit(media_url).path.rsplit("/", 1)[-1] or "file"
        timestamp = item.get("timestamp") or item.get("created_at")
        if timestamp is not None:
            event["timestamp"] = timestamp
        events.append(event)
    events.sort(key=lambda event: str(event.get("timestamp") or ""))
    return events
