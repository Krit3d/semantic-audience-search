from typing import Any
from urllib.parse import urlsplit


def _public_inbox(payload: dict[str, Any]) -> dict[str, Any] | None:
    result = payload.get("result")
    if not isinstance(result, dict):
        return None
    message = result.get("message")
    if not isinstance(message, dict):
        return None
    inner_result = message.get("result")
    if not isinstance(inner_result, dict):
        return None
    inbox = inner_result.get("inbox")
    return inbox if isinstance(inbox, dict) else None


def extract_inbox_threads(payload: dict[str, Any]) -> list[dict[str, Any]]:
    public_inbox = _public_inbox(payload)
    if public_inbox is not None:
        threads = public_inbox.get("threads")
    else:
        data = payload.get("data")
        if not isinstance(data, dict):
            return []
        threads = data.get("threads")
    if not isinstance(threads, list):
        return []
    return [thread for thread in threads if isinstance(thread, dict)]


def extract_thread(payload: dict[str, Any]) -> dict[str, Any] | None:
    result = payload.get("result")
    if isinstance(result, dict):
        message = result.get("message")
        if isinstance(message, dict):
            inner_result = message.get("result")
            if isinstance(inner_result, dict):
                thread = inner_result.get("thread")
                if isinstance(thread, dict):
                    return thread
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    thread = data.get("thread")
    return thread if isinstance(thread, dict) else None


def inbox_has_older(payload: dict[str, Any]) -> bool:
    inbox = _public_inbox(payload)
    return bool(inbox and inbox.get("has_older") is True)


def inbox_oldest_cursor(payload: dict[str, Any]) -> Any | None:
    inbox = _public_inbox(payload)
    if not inbox:
        return None
    cursor = inbox.get("oldest_cursor")
    if isinstance(cursor, (str, int, dict)) and not isinstance(cursor, bool) and cursor:
        return cursor
    return None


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
    if item_type == "voice_media":
        media = media.get("media")
    if isinstance(media.get("media"), dict):
        media = media["media"]
    if not isinstance(media, dict):
        return None
    image_versions = media.get("image_versions2")
    if isinstance(image_versions, dict):
        candidates = image_versions.get("candidates")
        if isinstance(candidates, list):
            for candidate in candidates:
                if isinstance(candidate, dict) and isinstance(candidate.get("url"), str):
                    return candidate["url"]
    video_versions = media.get("video_versions")
    if isinstance(video_versions, list):
        for candidate in video_versions:
            if isinstance(candidate, dict) and isinstance(candidate.get("url"), str):
                return candidate["url"]
    audio = media.get("audio")
    if isinstance(audio, dict) and isinstance(audio.get("audio_src"), str):
        return audio["audio_src"]
    for key in ("audio_src", "url", "download_url", "file_url"):
        if isinstance(media.get(key), str):
            return media[key]
    return None


def _xma_text(value: Any) -> str | None:
    entries = value if isinstance(value, list) else [value]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        title = entry.get("title_text") or entry.get("header_title_text")
        target_url = entry.get("target_url")
        parts = []
        if isinstance(title, str) and title.strip():
            parts.append(title.strip())
        if isinstance(target_url, str) and target_url.strip():
            parts.append(target_url.strip())
        if parts:
            return "\n".join(parts)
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
    if item_type.startswith("xma_"):
        xma_text = _xma_text(item.get(item_type))
        if xma_text:
            return xma_text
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
        is_outgoing = item.get("is_sent_by_viewer") is True
        item_id = item.get("item_id") or item.get("id")
        if not isinstance(item_id, (str, int)) or isinstance(item_id, bool) or not str(item_id):
            continue
        user_id = item.get("user_id") or item.get("sender_id") or item.get("author_id")
        if is_outgoing:
            username = next(
                (name for name in participants.values() if name != normalized_account),
                "",
            )
        else:
            username = participants.get(str(user_id)) if user_id is not None else ""
            if not username:
                username = _clean_login(item.get("username") or item.get("sender"))
        if not username or (not is_outgoing and username == normalized_account):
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
            "direction": "outbound" if is_outgoing else "inbound",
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
