"""Strict metadata contract for Telegram contacts used by CRM communications."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.parser.creators.core.contacts import is_valid_telegram_handle, normalize_telegram_handle

TELEGRAM_CANDIDATES_KEY = "telegram_contact_candidates"
TELEGRAM_VERIFIED_KEY = "telegram_verified_contacts"
PROFILE_VERIFIED = "profile_verified"
REACHABLE = "reachable"
TWO_WAY = "two_way"
ACTIVE_STATUSES = {PROFILE_VERIFIED, REACHABLE, TWO_WAY}
ROLES = {"personal", "manager", "direct"}
MIN_STRONG_EVIDENCE_SCORE = 85


def utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _evidence(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    result = []
    for item in items:
        if not isinstance(item, dict):
            continue
        source = item.get("source_type")
        score = item.get("best_score", item.get("score"))
        role = item.get("role")
        if not isinstance(source, str) or not isinstance(score, int) or role not in ROLES:
            continue
        result.append({
            "source_type": source,
            "score": score,
            "role": role,
            "channel_id": str(item["channel_id"]) if item.get("channel_id") is not None else None,
            "channel_username": item.get("channel_username") if isinstance(item.get("channel_username"), str) else None,
            "message_id": item.get("message_id") if isinstance(item.get("message_id"), int) else None,
            "message_url": item.get("message_url") if isinstance(item.get("message_url"), str) else None,
        })
    return result


def make_profile_verified_contact(
    *,
    telegram_id: int,
    username: str,
    role: str,
    evidence: list[dict[str, Any]],
    session_count: int,
    verified_at: str | None = None,
) -> dict[str, Any]:
    normalized = normalize_telegram_handle(username)
    if telegram_id <= 0 or not is_valid_telegram_handle(normalized):
        raise ValueError("A valid Telegram user id and username are required")
    if role not in ROLES or session_count < 2:
        raise ValueError("Strong role evidence and two independent sessions are required")
    clean_evidence = _evidence(evidence)
    if not any(item["score"] >= MIN_STRONG_EVIDENCE_SCORE for item in clean_evidence):
        raise ValueError("At least one strong evidence item is required")
    return {
        "telegram_id": str(telegram_id),
        "username": normalized,
        "role": role,
        "status": PROFILE_VERIFIED,
        "verified_at": verified_at or utc_iso(),
        "verification": {
            "method": "two_session_profile_resolution",
            "session_count": session_count,
            "entity_type": "user",
            "message_probe_sent": False,
        },
        "evidence": clean_evidence,
    }


def metadata_envelope(contacts: list[dict[str, Any]], *, updated_at: str | None = None) -> dict[str, Any]:
    return {"schema_version": 1, "updated_at": updated_at or utc_iso(), "contacts": contacts}


def get_verified_telegram_contacts(raw_metadata: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(raw_metadata, dict):
        return []
    envelope = raw_metadata.get(TELEGRAM_VERIFIED_KEY)
    if not isinstance(envelope, dict) or envelope.get("schema_version") != 1:
        return []
    contacts = envelope.get("contacts")
    if not isinstance(contacts, list):
        return []
    result = []
    seen: set[str] = set()
    for item in contacts:
        if not isinstance(item, dict) or item.get("status") not in ACTIVE_STATUSES:
            continue
        telegram_id = item.get("telegram_id")
        username = normalize_telegram_handle(item.get("username")) if isinstance(item.get("username"), str) else ""
        role = item.get("role")
        verification = item.get("verification")
        evidence = _evidence(item.get("evidence"))
        if (
            not isinstance(telegram_id, str)
            or not telegram_id.isdigit()
            or int(telegram_id) <= 0
            or telegram_id in seen
            or not is_valid_telegram_handle(username)
            or role not in ROLES
            or not isinstance(item.get("verified_at"), str)
            or not isinstance(verification, dict)
            or verification.get("entity_type") != "user"
            or not isinstance(verification.get("session_count"), int)
            or verification["session_count"] < 2
            or not any(entry["score"] >= MIN_STRONG_EVIDENCE_SCORE for entry in evidence)
        ):
            continue
        clean = dict(item)
        clean["username"] = username
        clean["evidence"] = evidence
        result.append(clean)
        seen.add(telegram_id)
    role_priority = {"direct": 0, "personal": 1, "manager": 2}
    result.sort(key=lambda item: (role_priority.get(item.get("role"), 3), item["username"]))
    return result
