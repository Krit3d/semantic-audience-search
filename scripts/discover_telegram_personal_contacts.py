"""Discover personal Telegram users through all verified Instagram authors.

Read-only with respect to Telegram and PostgreSQL. Requires an exclusive session,
a configured proxy and persistent conservative request limits. Never sends
messages, joins chats or updates account rows.
"""

import argparse
import asyncio
import csv
import json
import logging
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, cast

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text
from telethon import TelegramClient
from telethon.errors import RPCError
from telethon.network.connection.tcpintermediate import ConnectionTcpIntermediate
from telethon.network.connection.tcpmtproxy import ConnectionTcpMTProxyRandomizedIntermediate

from src.api.services.telegram_channel_discovery import TelegramChannelDiscovery, TelegramSeed
from src.api.services.telegram_session_safety import (
    TelegramSessionCooldown,
    TelegramSessionSafety,
)
from src.config.config import load_settings
from src.db.database import Database
from src.parser.creators.core.contacts import extract_telegram_contacts, normalize_telegram_handle
from src.parser.creators.core.contacts.extractors.links import extract_bio_links
from src.utils.proxy import build_telethon_proxy

logger = logging.getLogger("telegram_personal_discovery")
_FIELDS = ("telegram_handles", "telegram_personal", "advertising_telegrams", "telegram_channels")
_CONTACT_FIELDS = [
    "account_id", "instagram_username", "shortlisted", "telegram_id", "username",
    "resolved_with_session", "profile_resolvable", "best_score", "roles",
    "evidence_count", "evidence_json",
]
_COVERAGE_FIELDS = ["account_id", "status", "seed_count", "contact_count", "error", "processed_at"]


def _text_seeds(value: str | None, source: str) -> list[TelegramSeed]:
    if not isinstance(value, str) or not value:
        return []
    return [TelegramSeed(normalize_telegram_handle(item.handle), source) for item in extract_telegram_contacts(value)]


def extract_account_seeds(raw_metadata: dict[str, Any] | None) -> list[TelegramSeed]:
    if not isinstance(raw_metadata, dict):
        return []
    seeds: list[TelegramSeed] = []
    contacts = raw_metadata.get("contacts")
    contacts = contacts if isinstance(contacts, dict) else {}
    for field in _FIELDS:
        values = contacts.get(field)
        if not isinstance(values, list):
            continue
        seeds.extend(
            TelegramSeed(normalize_telegram_handle(value), f"metadata:{field}")
            for value in values if isinstance(value, str) and value.strip()
        )
    seeds.extend(_text_seeds(raw_metadata.get("biography"), "instagram_biography"))
    external_links = raw_metadata.get("external_links")
    if isinstance(external_links, list):
        for url in external_links:
            if isinstance(url, str):
                seeds.extend(_text_seeds(url, "instagram_external_link"))
    seeds.extend(_text_seeds(raw_metadata.get("link_in_bio"), "instagram_link_in_bio"))
    payload = raw_metadata.get("raw_profile_payload")
    if not isinstance(payload, dict):
        return seeds
    seeds.extend(_text_seeds(payload.get("biography"), "raw_instagram_biography"))
    seeds.extend(_text_seeds(payload.get("external_url"), "raw_instagram_external_url"))
    raw_links = payload.get("bio_links")
    if isinstance(raw_links, list):
        for link in extract_bio_links(raw_links):
            seeds.extend(_text_seeds(f"{link.title or ''}\n{link.url}", "instagram_bio_link"))
    return seeds


async def _load_accounts(
    db: Database,
    only_shortlisted: bool,
    account_ids: list[int],
    shard_count: int,
    shard_index: int,
) -> list[dict[str, Any]]:
    query = text("""
        SELECT a.id, a.username, a.raw_metadata,
               EXISTS (
                   SELECT 1 FROM user_shortlists AS s
                   WHERE s.account_id = a.id AND s.is_shortlisted
               ) AS shortlisted
        FROM accounts AS a
        WHERE a.platform = 'INSTAGRAM'
          AND a.status = 'verified'
          AND (:only_shortlisted = false OR EXISTS (
              SELECT 1 FROM user_shortlists AS s
              WHERE s.account_id = a.id AND s.is_shortlisted
          ))
          AND (:filter_account_ids = false OR a.id = ANY(CAST(:account_ids AS bigint[])))
          AND (:shard_count = 1 OR a.id % :shard_count = :shard_index)
        ORDER BY shortlisted DESC, a.id ASC
    """)
    async with db.async_session() as session:
        await session.execute(text("SET TRANSACTION READ ONLY"))
        rows = (await session.execute(query, {
            "only_shortlisted": only_shortlisted,
            "filter_account_ids": bool(account_ids),
            "account_ids": account_ids or [0],
            "shard_count": shard_count,
            "shard_index": shard_index,
        })).mappings().all()
    return [dict(row) for row in rows]


def _contact_row(account: dict[str, Any], contact: Any, session_name: str) -> dict[str, Any]:
    evidence = []
    for item in contact.evidences:
        serialized = asdict(item)
        serialized["message_url"] = item.message_url
        evidence.append(serialized)
    return {
        "account_id": account["id"],
        "instagram_username": account.get("username") or "",
        "shortlisted": account["shortlisted"],
        "telegram_id": contact.telegram_id,
        "username": contact.username or "",
        "resolved_with_session": session_name,
        "profile_resolvable": True,
        "best_score": contact.best_score,
        "roles": "|".join(contact.roles),
        "evidence_count": len(evidence),
        "evidence_json": json.dumps(evidence, ensure_ascii=False),
    }


def _check_header(path: Path, fieldnames: list[str]) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return False
    with path.open(encoding="utf-8", newline="") as handle:
        if csv.DictReader(handle).fieldnames != fieldnames:
            raise ValueError(f"Refusing to mix incompatible CSV files: {path}")
    return True


def _completed_accounts(path: Path) -> set[int]:
    if not _check_header(path, _COVERAGE_FIELDS):
        return set()
    with path.open(encoding="utf-8", newline="") as handle:
        return {
            int(row["account_id"]) for row in csv.DictReader(handle)
            if row["status"] in {"completed", "no_seeds"}
        }


def _coverage_row(account_id: int, status: str, seeds: int, contacts: int, error: str = "") -> dict[str, Any]:
    return {
        "account_id": account_id,
        "status": status,
        "seed_count": seeds,
        "contact_count": contacts,
        "error": error,
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }


async def run(args: argparse.Namespace) -> int:
    supplied_session = Path(args.session).expanduser().resolve()
    session_file = supplied_session if supplied_session.suffix == ".session" else supplied_session.with_suffix(".session")
    if not session_file.is_file():
        raise FileNotFoundError(f"Telethon session not found: {session_file}")
    config_path = session_file.with_suffix(".json")
    config: dict[str, Any] = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    proxy_url = args.proxy_url or config.get("proxy_url")
    if not isinstance(proxy_url, str) or not proxy_url.strip():
        raise ValueError("A proxy is required; direct connections are forbidden")
    proxy = build_telethon_proxy(proxy_url)
    if proxy is None:
        raise ValueError("Proxy configuration is required")
    if args.shard_count < 1 or not 0 <= args.shard_index < args.shard_count:
        raise ValueError("Require shard-count >= 1 and 0 <= shard-index < shard-count")

    settings = load_settings()
    api_id = int(config.get("api_id") or settings.api_id)
    api_hash = str(config.get("api_hash") or settings.api_hash)
    db = Database(settings.db_url, echo=False)
    connection = ConnectionTcpMTProxyRandomizedIntermediate if proxy.get("is_mtproxy") else ConnectionTcpIntermediate
    client = TelegramClient(
        str(session_file.with_suffix("")), api_id, api_hash,
        proxy=cast(dict[str, Any], proxy), connection=connection, timeout=30,
        flood_sleep_threshold=1,
        device_model=str(config.get("device_model") or "Desktop"),
        app_version=str(config.get("app_version") or "1.0.0"),
        system_version=str(config.get("system_version") or "Windows 10"),
        lang_code=str(config.get("lang_code") or "en"),
        system_lang_code=str(config.get("system_lang_code") or "en"),
    )
    safety = TelegramSessionSafety(
        session_file,
        min_interval_s=args.min_interval,
        hourly_limit=args.hourly_limit,
        daily_limit=args.daily_limit,
    )
    safety.acquire()
    discovery = TelegramChannelDiscovery(
        client, post_limit=args.post_limit, discussion_post_limit=args.discussion_post_limit,
        max_channels=args.max_channels, max_depth=args.max_depth,
        delay_s=args.delay, max_flood_wait_s=args.max_flood_wait, safety=safety,
        include_admins=args.include_admins, include_discussions=args.include_discussions,
    )
    output_path = Path(args.output).expanduser().resolve()
    coverage_path = Path(args.coverage_output).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    coverage_path.parent.mkdir(parents=True, exist_ok=True)
    completed = _completed_accounts(coverage_path)
    has_contacts_header = _check_header(output_path, _CONTACT_FIELDS)
    has_coverage_header = _check_header(coverage_path, _COVERAGE_FIELDS)
    errors = 0
    try:
        accounts = await _load_accounts(db, args.only_shortlisted, args.account_id, args.shard_count, args.shard_index)
        if args.limit > 0:
            accounts = accounts[:args.limit]
        await safety.call(client.connect)
        if not await safety.call(client.is_user_authorized):
            raise RuntimeError("Telethon session is not authorized")

        with output_path.open("a", encoding="utf-8", newline="") as contacts_handle, coverage_path.open("a", encoding="utf-8", newline="") as coverage_handle:
            writer = csv.DictWriter(contacts_handle, fieldnames=_CONTACT_FIELDS)
            coverage = csv.DictWriter(coverage_handle, fieldnames=_COVERAGE_FIELDS)
            if not has_contacts_header:
                writer.writeheader()
            if not has_coverage_header:
                coverage.writeheader()
            for account in accounts:
                account_id = int(account["id"])
                if account_id in completed:
                    continue
                seeds = extract_account_seeds(account.get("raw_metadata"))
                if not seeds:
                    coverage.writerow(_coverage_row(account_id, "no_seeds", 0, 0))
                    coverage_handle.flush()
                    completed.add(account_id)
                    continue
                contacts = []
                discovery_error: RPCError | None = None
                while True:
                    try:
                        contacts = await discovery.discover(seeds)
                        break
                    except TelegramSessionCooldown:
                        await safety.wait_until_ready()
                    except RPCError as error:
                        discovery_error = error
                        break
                if discovery_error is not None:
                    errors += 1
                    coverage.writerow(_coverage_row(account_id, "error", len(seeds), 0, type(discovery_error).__name__))
                    coverage_handle.flush()
                    logger.warning("Discovery stopped for account %s: %s", account_id, type(discovery_error).__name__)
                    continue
                for contact in contacts:
                    writer.writerow(_contact_row(account, contact, session_file.name))
                contacts_handle.flush()
                coverage.writerow(_coverage_row(account_id, "completed", len(seeds), len(contacts)))
                coverage_handle.flush()
                completed.add(account_id)
                logger.info("Account %d/%d id=%d seeds=%d contacts=%d", len(completed), len(accounts), account_id, len(seeds), len(contacts))
    finally:
        if client.is_connected():
            await cast(Awaitable[None], client.disconnect())
        safety.close()
        await db.close()
    logger.info("Finished: accounts=%d errors=%d output=%s", len(completed), errors, output_path)
    return 2 if errors else 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True, help="Explicit path to a .session file")
    parser.add_argument("--proxy-url", help="Override proxy_url from the session JSON")
    parser.add_argument("--output", default="var/lib/telegram_personal_discovery.csv")
    parser.add_argument("--coverage-output", default="var/lib/telegram_personal_discovery.coverage.csv")
    parser.add_argument("--only-shortlisted", action="store_true")
    parser.add_argument("--account-id", type=int, action="append", default=[])
    parser.add_argument("--limit", type=int, default=0, help="Maximum authors; 0 means all")
    parser.add_argument("--shard-count", type=int, default=1)
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--max-channels", type=int, default=5)
    parser.add_argument("--max-depth", type=int, default=1)
    parser.add_argument("--post-limit", type=int, default=30)
    parser.add_argument("--discussion-post-limit", type=int, default=20)
    parser.add_argument("--delay", type=float, default=0.35)
    parser.add_argument("--max-flood-wait", type=int, default=60)
    parser.add_argument("--include-admins", action="store_true", help="Expensive and usually below the verification threshold")
    parser.add_argument("--include-discussions", action="store_true", help="Opt-in: requires additional admin/history RPC calls")
    parser.add_argument("--min-interval", type=float, default=8.0)
    parser.add_argument("--hourly-limit", type=int, default=60)
    parser.add_argument("--daily-limit", type=int, default=600)
    return parser.parse_args()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    raise SystemExit(asyncio.run(run(parse_args())))
