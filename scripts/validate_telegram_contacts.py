"""Validate discovered Telegram profiles with one exclusive Telethon session.

No messages are sent and PostgreSQL is not modified. A second independent run is
required before a contact can become profile_verified in account metadata.
"""

import argparse
import asyncio
import csv
import glob
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, cast

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from telethon import TelegramClient
from telethon.errors import RPCError, UsernameInvalidError, UsernameNotOccupiedError
from telethon.network.connection.tcpintermediate import ConnectionTcpIntermediate
from telethon.network.connection.tcpmtproxy import ConnectionTcpMTProxyRandomizedIntermediate
from telethon.tl.types import User

from src.api.services.telegram_entity_cache import cache_session_entity, entity_from_cache
from src.api.services.telegram_entity_classifier import TelegramEntityKind, classify_telethon_entity
from src.api.services.telegram_session_safety import TelegramSessionCooldown, TelegramSessionSafety
from src.config.config import load_settings
from src.utils.proxy import build_telethon_proxy

logger = logging.getLogger("telegram_contact_validator")
_FIELDS = [
    "account_id", "instagram_username", "telegram_id", "username", "best_score", "roles",
    "evidence_json", "resolved_with_session", "checked_at", "profile_status", "entity_type", "reason",
]


def _inputs(patterns: list[str]) -> list[Path]:
    paths: set[Path] = set()
    for pattern in patterns:
        matches = glob.glob(pattern)
        paths.update(
            Path(item).resolve() for item in matches
            if Path(item).is_file() and not Path(item).name.endswith(".coverage.csv")
        )
    if not paths:
        raise FileNotFoundError("No discovery CSV files matched --input")
    return sorted(paths)


def _load_candidates(patterns: list[str]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for path in _inputs(patterns):
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                username = row.get("username", "").strip().lower()
                telegram_id = row.get("telegram_id", "").strip()
                if not username or not telegram_id.isdigit():
                    continue
                key = (row["account_id"], telegram_id)
                evidence = json.loads(row.get("evidence_json") or "[]")
                if key not in grouped:
                    grouped[key] = {
                        "account_id": row["account_id"],
                        "instagram_username": row.get("instagram_username", ""),
                        "telegram_id": telegram_id,
                        "username": username,
                        "best_score": int(row.get("best_score") or 0),
                        "roles": set((row.get("roles") or "").split("|")),
                        "evidence": evidence,
                    }
                else:
                    current = grouped[key]
                    current["best_score"] = max(current["best_score"], int(row.get("best_score") or 0))
                    current["roles"].update((row.get("roles") or "").split("|"))
                    markers = {json.dumps(item, sort_keys=True) for item in current["evidence"]}
                    current["evidence"].extend(item for item in evidence if json.dumps(item, sort_keys=True) not in markers)
    return [grouped[key] for key in sorted(grouped, key=lambda item: (int(item[0]), int(item[1])))]


def _row(candidate: dict[str, Any], session_name: str, status: str, entity_type: str, reason: str) -> dict[str, Any]:
    return {
        "account_id": candidate["account_id"],
        "instagram_username": candidate["instagram_username"],
        "telegram_id": candidate["telegram_id"],
        "username": candidate["username"],
        "best_score": candidate["best_score"],
        "roles": "|".join(sorted(candidate["roles"] - {""})),
        "evidence_json": json.dumps(candidate["evidence"], ensure_ascii=False),
        "resolved_with_session": session_name,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "profile_status": status,
        "entity_type": entity_type,
        "reason": reason,
    }


def _completed(path: Path, session_name: str) -> set[tuple[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return set()
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != _FIELDS:
            raise ValueError(f"Refusing to mix incompatible validation CSV: {path}")
        return {
            (row["account_id"], row["telegram_id"]) for row in reader
            if row["resolved_with_session"] == session_name and row["profile_status"] != "error"
        }


async def _inspect(
    client: TelegramClient,
    safety: TelegramSessionSafety,
    candidate: dict[str, Any],
    *,
    store: Any = None,
    session_name: str = "",
) -> tuple[str, str, str]:
    cached = store.cached_session_entity(session_name, candidate["username"]) if store is not None and session_name else None
    if cached is not None:
        entity = entity_from_cache(cached)
    else:
        try:
            entity = await safety.call(client.get_entity, candidate["username"], method="resolve")
        except (UsernameNotOccupiedError, UsernameInvalidError, ValueError):
            if store is not None and session_name:
                cache_session_entity(store, session_name, candidate["username"], None)
            return "rejected", "invalid", "username_not_found"
        if store is not None and session_name:
            cache_session_entity(store, session_name, candidate["username"], entity)
    if entity is None:
        return "rejected", "invalid", "username_not_found"
    if not isinstance(entity, User):
        return "rejected", classify_telethon_entity(entity).kind.value, "not_a_personal_user"
    classification = classify_telethon_entity(entity)
    if classification.kind is not TelegramEntityKind.USER:
        return "rejected", classification.kind.value, "not_a_personal_user"
    if classification.telegram_id != int(candidate["telegram_id"]):
        return "rejected", "user", "telegram_id_mismatch"
    resolved_username = (entity.username or "").lower()
    if resolved_username != candidate["username"]:
        return "rejected", "user", "username_mismatch"
    if not isinstance(entity.access_hash, int):
        return "unverified", "user", "missing_access_hash"
    for flag in ("restricted", "scam", "fake", "deleted", "bot"):
        if bool(getattr(entity, flag, False)):
            return "rejected", "user", f"user_{flag}"
    return "session_profile_verified", "user", "independent_profile_resolution"


async def run(args: argparse.Namespace) -> int:
    supplied_session = Path(args.session).expanduser().resolve()
    session_file = supplied_session if supplied_session.suffix == ".session" else supplied_session.with_suffix(".session")
    if not session_file.is_file():
        raise FileNotFoundError(f"Telethon session not found: {session_file}")
    config_path = session_file.with_suffix(".json")
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    proxy_url = args.proxy_url or config.get("proxy_url")
    proxy = build_telethon_proxy(proxy_url) if isinstance(proxy_url, str) and proxy_url.strip() else None
    if proxy is None:
        raise ValueError("A configured proxy is required; direct connections are forbidden")

    settings = load_settings()
    api_id = int(config.get("api_id") or settings.api_id)
    api_hash = str(config.get("api_hash") or settings.api_hash)
    connection = ConnectionTcpMTProxyRandomizedIntermediate if proxy.get("is_mtproxy") else ConnectionTcpIntermediate
    client = TelegramClient(
        str(session_file.with_suffix("")), api_id, api_hash,
        proxy=cast(dict[str, Any], proxy), connection=connection, timeout=30, flood_sleep_threshold=1,
        device_model=str(config.get("device_model") or "Desktop"),
        app_version=str(config.get("app_version") or "1.0.0"),
        system_version=str(config.get("system_version") or "Windows 10"),
    )
    safety = TelegramSessionSafety(
        session_file, min_interval_s=args.min_interval,
        hourly_limit=args.hourly_limit, daily_limit=args.daily_limit,
    )
    safety.acquire()
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    session_name = session_file.name
    completed = _completed(output, session_name)
    errors = 0
    try:
        candidates = _load_candidates(args.input)
        if args.limit > 0:
            candidates = candidates[:args.limit]
        await safety.call(client.connect)
        if not await safety.call(client.is_user_authorized):
            raise RuntimeError("Telethon session is not authorized")
        exists = output.exists() and output.stat().st_size > 0
        with output.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=_FIELDS)
            if not exists:
                writer.writeheader()
            for index, candidate in enumerate(candidates, start=1):
                key = (candidate["account_id"], candidate["telegram_id"])
                if key in completed:
                    continue
                if candidate["best_score"] < 85 or not candidate["roles"].intersection({"personal", "manager", "direct"}):
                    writer.writerow(_row(candidate, session_name, "unverified", "unknown", "insufficient_evidence"))
                    handle.flush()
                    completed.add(key)
                    continue
                while True:
                    try:
                        status, entity_type, reason = await _inspect(client, safety, candidate)
                        break
                    except TelegramSessionCooldown:
                        await safety.wait_until_ready()
                    except RPCError as error:
                        status, entity_type, reason = "error", "unknown", type(error).__name__
                        break
                if status == "error":
                    errors += 1
                else:
                    completed.add(key)
                writer.writerow(_row(candidate, session_name, status, entity_type, reason))
                handle.flush()
                if index % 50 == 0:
                    logger.info("Processed %d/%d candidates", index, len(candidates))
    finally:
        if client.is_connected():
            await cast(Awaitable[None], client.disconnect())
        safety.close()
    logger.info("Finished validation: output=%s errors=%d", output, errors)
    return 2 if errors else 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True)
    parser.add_argument("--proxy-url")
    parser.add_argument("--input", action="append", required=True, help="Discovery CSV path or glob; repeatable")
    parser.add_argument("--output", required=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--min-interval", type=float, default=8.0)
    parser.add_argument("--hourly-limit", type=int, default=60)
    parser.add_argument("--daily-limit", type=int, default=400)
    return parser.parse_args()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    raise SystemExit(asyncio.run(run(parse_args())))
