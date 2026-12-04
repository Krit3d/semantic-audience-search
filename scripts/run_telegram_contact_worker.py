"""Run leased discovery and streaming two-session validation from SQLite.

This worker never writes to PostgreSQL and never sends Telegram messages.
Apply is a separate, explicitly invoked stage with its own backup.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Awaitable, cast

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import httpx
from telethon import TelegramClient
from telethon.errors import RPCError
from telethon.network.connection.tcpintermediate import ConnectionTcpIntermediate
from telethon.network.connection.tcpmtproxy import ConnectionTcpMTProxyRandomizedIntermediate

from scripts.validate_telegram_contacts import _inspect
from src.api.services.telegram_channel_discovery import TelegramSeed
from src.api.services.telegram_adaptive_safety import AdaptiveTelegramSessionSafety
from src.api.services.telegram_contact_store import TelegramContactStore
from src.api.services.telegram_floodgate import TelegramFloodgate
from src.api.services.telegram_pool_safety import TelegramPoolSafety
from src.api.services.telegram_rolling_safety import RollingTelegramSessionSafety
from src.api.services.telegram_session_safety import TelegramSessionCooldown
from src.api.services.telegram_staged_discovery import StagedTelegramChannelDiscovery
from src.config.config import load_settings
from src.utils.proxy import build_telethon_proxy

logger = logging.getLogger("telegram_contact_worker")

SESSION_POOL_HEARTBEAT_S = 30.0


async def _heartbeat(settings: Any, session_name: str, processed: int, validations: int, error: str | None = None) -> None:
    secret = getattr(settings, "media_bridge_secret", None)
    if not secret:
        return
    base_url = os.getenv("SESSION_POOL_BRIDGE_URL", "http://media_bridge:8090").rstrip("/")
    payload = {
        "storage_name": session_name,
        "location": "contact",
        "processed_total": processed,
        "validations_total": validations,
        "last_error_code": error,
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.post(
                f"{base_url}/internal/session-pool/heartbeat",
                headers={"X-Bridge-Secret": secret},
                json=payload,
            )
        if response.is_error:
            logger.warning("Session pool heartbeat rejected: HTTP %s", response.status_code)
    except httpx.HTTPError as exc:
        logger.warning("Session pool heartbeat unavailable: %s", type(exc).__name__)


def _evidence_json(contact: Any) -> str:
    evidence = []
    for item in contact.evidences:
        serialized = asdict(item)
        serialized["message_url"] = item.message_url
        evidence.append(serialized)
    return json.dumps(evidence, ensure_ascii=False)


def _persist_discovered_contact(
    store: TelegramContactStore,
    account_id: int,
    contact: Any,
    session_name: str,
) -> bool:
    row = {
        "account_id": account_id,
        "telegram_id": contact.telegram_id,
        "username": (contact.username or "").lower(),
        "best_score": contact.best_score,
        "roles": "|".join(contact.roles),
        "evidence_json": _evidence_json(contact),
        "discovered_by": session_name,
    }
    store.upsert_contact(row)
    if not contact.profile_verified:
        return False
    inserted = store.record_discovery_validation(row, session_name)
    if inserted:
        logger.info(
            "Validation account=%s telegram_id=%s status=session_profile_verified reason=discovery_entity_reuse",
            account_id, contact.telegram_id,
        )
    return inserted


def _client(session_file: Path, config: dict[str, Any], proxy_url: str) -> TelegramClient:
    proxy = build_telethon_proxy(proxy_url)
    if proxy is None:
        raise ValueError("A configured proxy is required; direct connections are forbidden")
    settings = load_settings()
    connection = ConnectionTcpMTProxyRandomizedIntermediate if proxy.get("is_mtproxy") else ConnectionTcpIntermediate
    return TelegramClient(
        str(session_file.with_suffix("")),
        int(config.get("api_id") or settings.api_id),
        str(config.get("api_hash") or settings.api_hash),
        proxy=cast(dict[str, Any], proxy), connection=connection, timeout=30,
        flood_sleep_threshold=1,
        device_model=str(config.get("device_model") or "Desktop"),
        app_version=str(config.get("app_version") or "1.0.0"),
        system_version=str(config.get("system_version") or "Windows 10"),
        lang_code=str(config.get("lang_code") or "en"),
        system_lang_code=str(config.get("system_lang_code") or "en"),
    )


async def _validate(client: TelegramClient, safety: RollingTelegramSessionSafety, store: TelegramContactStore, session_name: str) -> bool:
    contact = store.claim_validation(session_name)
    if contact is None:
        return False
    candidate = {
        **contact,
        "telegram_id": str(contact["telegram_id"]),
        "evidence": json.loads(contact["evidence_json"]),
    }
    try:
        status, entity_type, reason = await _inspect(
            client, safety, candidate, store=store, session_name=session_name,
        )
        store.complete_validation(contact, session_name, status, entity_type, reason)
        logger.info(
            "Validation account=%s telegram_id=%s status=%s reason=%s",
            contact["account_id"], contact["telegram_id"], status, reason,
        )
    except TelegramSessionCooldown:
        store.release_validation(contact, session_name)
        await safety.wait_until_ready()
    except RPCError as error:
        store.complete_validation(contact, session_name, "error", "unknown", type(error).__name__)
    except Exception:
        store.release_validation(contact, session_name)
        raise
    return True


def _build_safety(session_file: Path, args: argparse.Namespace) -> RollingTelegramSessionSafety:
    if args.adaptive_safety:
        pool_path = Path(args.pool_safety_store).expanduser().resolve() if args.pool_safety_store else Path(args.store).expanduser().resolve().with_name("pool-safety.sqlite3")
        pool = TelegramPoolSafety(
            pool_path,
            resolve_hourly_limit=args.pool_resolve_hourly_limit,
        )
        return AdaptiveTelegramSessionSafety(
            session_file,
            pool_safety=pool,
            global_min_interval_s=args.adaptive_min_interval,
            total_hourly_limit=args.adaptive_total_hourly_limit,
            total_daily_limit=args.adaptive_total_daily_limit,
            resolve_hourly_limit=args.adaptive_resolve_hourly_limit,
            resolve_daily_limit=args.adaptive_resolve_daily_limit,
        )
    return RollingTelegramSessionSafety(
        session_file,
        min_interval_s=args.min_interval,
        hourly_limit=args.hourly_limit,
        daily_limit=args.daily_limit,
        smooth_daily=not args.no_smooth_daily,
    )


async def run(args: argparse.Namespace) -> int:
    session_file = Path(args.session).expanduser().resolve()
    if session_file.suffix != ".session":
        session_file = session_file.with_suffix(".session")
    if not session_file.is_file():
        raise FileNotFoundError(session_file)
    config_path = session_file.with_suffix(".json")
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    proxy_url = args.proxy_url or config.get("proxy_url")
    if not isinstance(proxy_url, str) or not proxy_url.strip():
        raise ValueError("A proxy is required; direct connections are forbidden")

    settings = load_settings()
    store = TelegramContactStore(args.store)
    client = _client(session_file, config, proxy_url)
    session_name = session_file.name
    floodgate = TelegramFloodgate(
        client, session_file,
        resolve_max_calls=args.floodgate_resolve_max_calls,
        resolve_window_s=args.floodgate_resolve_window,
        resolve_hourly_limit=args.floodgate_resolve_hourly_limit,
        resolve_jitter_s=args.floodgate_resolve_jitter,
    ) if args.floodgate else None
    safety = _build_safety(session_file, args)
    safety.acquire()
    discovery = StagedTelegramChannelDiscovery(
        client, post_limit=args.post_limit, max_channels=args.max_channels,
        max_depth=args.max_depth, delay_s=args.delay, safety=safety,
        include_admins=False, include_discussions=False,
        store=store, session_name=session_name, cache_ttl_seconds=args.cache_ttl,
    )
    processed = 0
    validations = 0
    last_heartbeat = 0.0
    try:
        # These are local client lifecycle operations, not Telegram API requests.
        await client.connect()
        if not await client.is_user_authorized():
            raise RuntimeError("Telethon session is not authorized")
        await _heartbeat(settings, session_name, processed, validations)
        while processed < args.limit or args.limit <= 0:
            if time.monotonic() - last_heartbeat >= SESSION_POOL_HEARTBEAT_S:
                await _heartbeat(settings, session_name, processed, validations)
                last_heartbeat = time.monotonic()
            did_work = False
            if not args.no_validation and await _validate(client, safety, store, session_name):
                validations += 1
                did_work = True

            if args.limit <= 0 or processed < args.limit:
                account = store.claim_account(session_name)
                if account is not None:
                    did_work = True
                    try:
                        seeds = [TelegramSeed(item["handle"], item["source"]) for item in account["seeds"]]
                        if not seeds:
                            store.mark_account_status(account["id"], "no_seeds")
                            processed += 1
                        else:
                            try:
                                contacts = await discovery.discover(seeds)
                            except TelegramSessionCooldown:
                                store.release_account(account["id"], session_name)
                                account = None
                                await safety.wait_until_ready()
                            if account is not None:
                                for contact in contacts:
                                    if _persist_discovered_contact(store, account["id"], contact, session_name):
                                        validations += 1
                                store.mark_account_status(account["id"], "completed")
                                processed += 1
                                logger.info(
                                    "Discovered account=%s seeds=%d contacts=%d processed=%d stats=%s",
                                    account["id"], len(seeds), len(contacts), processed, store.stats(),
                                )
                    except RPCError as error:
                        if account is not None:
                            status = "error" if int(account.get("attempts") or 0) >= 2 else "pending"
                            store.mark_account_status(account["id"], status, type(error).__name__)
                        logger.warning("Discovery RPC error: %s", type(error).__name__)
                    except Exception:
                        if account is not None:
                            store.release_account(account["id"], session_name)
                        raise

            if not did_work:
                if args.once:
                    break
                await asyncio.sleep(args.idle_sleep)
    finally:
        if floodgate is not None:
            floodgate.close()
        if client.is_connected():
            await cast(Awaitable[None], client.disconnect())
        safety.close()
    print(json.dumps({
        "session": session_name, "discovered_accounts": processed,
        "validation_checks": validations, "stats": store.stats(),
    }, ensure_ascii=False))
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True)
    parser.add_argument("--store", required=True)
    parser.add_argument("--proxy-url")
    parser.add_argument("--limit", type=int, default=0, help="Discovery authors; 0 means unlimited")
    parser.add_argument("--once", action="store_true", help="Exit when no immediately claimable work remains")
    parser.add_argument("--no-validation", action="store_true")
    parser.add_argument("--no-smooth-daily", action="store_true")
    parser.add_argument("--idle-sleep", type=float, default=30.0)
    parser.add_argument("--min-interval", type=float, default=8.0)
    parser.add_argument("--hourly-limit", type=int, default=60)
    parser.add_argument("--daily-limit", type=int, default=600)
    parser.add_argument("--adaptive-safety", action="store_true")
    parser.add_argument("--pool-safety-store")
    parser.add_argument("--pool-resolve-hourly-limit", type=int, default=30)
    parser.add_argument("--adaptive-min-interval", type=float, default=300.0)
    parser.add_argument("--adaptive-total-hourly-limit", type=int, default=10)
    parser.add_argument("--adaptive-total-daily-limit", type=int, default=200)
    parser.add_argument("--adaptive-resolve-hourly-limit", type=int, default=4)
    parser.add_argument("--adaptive-resolve-daily-limit", type=int, default=80)
    parser.add_argument("--floodgate", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--floodgate-resolve-max-calls", type=int, default=20)
    parser.add_argument("--floodgate-resolve-window", type=float, default=60.0)
    parser.add_argument("--floodgate-resolve-hourly-limit", type=int, default=60)
    parser.add_argument("--floodgate-resolve-jitter", type=float, default=5.0)
    parser.add_argument("--cache-ttl", type=float, default=30 * 86400)
    parser.add_argument("--max-channels", type=int, default=5)
    parser.add_argument("--max-depth", type=int, default=1)
    parser.add_argument("--post-limit", type=int, default=30)
    parser.add_argument("--delay", type=float, default=0.35)
    return parser.parse_args()


if __name__ == "__main__":
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    raise SystemExit(asyncio.run(run(parse_args())))
