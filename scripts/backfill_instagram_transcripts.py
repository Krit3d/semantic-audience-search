"""Backfill eligible transcripts for newly parsed low-follower Instagram accounts."""

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text

from src.config.config import load_settings
from src.db.database import Database
from src.parser.creators.platforms.instagram.parser import InstagramParser
from src.parser.creators.sc_client import ScrapeCreatorsClient
from src.utils.logger import setup_logging

logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard", type=int, default=1)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--concurrency", type=int, default=12)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--account-id", type=int, action="append", default=[])
    args = parser.parse_args()
    if args.shards < 1 or not 1 <= args.shard <= args.shards or args.concurrency < 1 or args.limit < 0:
        parser.error("Invalid shard/concurrency/limit")
    return args


def duration_eligible(raw_metadata: dict[str, Any]) -> bool:
    payload = raw_metadata.get("raw_item_payload")
    payload = payload if isinstance(payload, dict) else {}
    raw = payload.get("video_duration") or payload.get("duration")
    if raw is None:
        return True
    try:
        return 3.0 <= float(raw) <= 120.0
    except (TypeError, ValueError):
        return True


async def run(args: argparse.Namespace) -> int:
    settings = load_settings()
    setup_logging(settings.log_level)
    db = Database(settings.db_url, pool_size=2, max_overflow=0)
    processed = 0
    errors = 0
    cursor = 0
    started = time.monotonic()
    async with ScrapeCreatorsClient(settings) as client:
        client.global_semaphore = asyncio.Semaphore(args.concurrency)
        parser = InstagramParser(db.async_session, client, settings)
        while args.limit == 0 or processed < args.limit:
            limit = min(500, args.limit - processed) if args.limit else 500
            async with db.async_session() as session:
                rows = (await session.execute(text("""
                    SELECT c.id, c.platform_content_id, c.raw_metadata ->> 'post_url' AS post_url,
                           c.raw_metadata
                    FROM content c
                    JOIN accounts a ON a.id = c.account_id
                    WHERE c.id > :cursor
                      AND a.platform = 'INSTAGRAM' AND a.status IN ('parsed', 'business', 'community')
                      AND a.subscribers_count BETWEEN 1 AND 5000
                      AND c.has_media = TRUE AND c.transcription IS NULL
                      AND c.raw_metadata ->> 'post_url' IS NOT NULL
                      AND COALESCE(c.raw_metadata ->> 'transcription_status', 'pending') IN ('pending', 'skipped')
                      AND c.published_at >= NOW() - MAKE_INTERVAL(days => :max_age)
                      AND (:shards = 1 OR a.id % :shards = :remainder)
                      AND (:filter_accounts = FALSE OR a.id = ANY(CAST(:account_ids AS bigint[])))
                    ORDER BY c.id
                    LIMIT :limit
                """), {
                    "cursor": cursor,
                    "max_age": settings.max_post_age_days,
                    "shards": args.shards,
                    "remainder": args.shard - 1,
                    "filter_accounts": bool(args.account_id),
                    "account_ids": args.account_id or [0],
                    "limit": limit,
                })).mappings().all()
            if not rows:
                break
            cursor = int(rows[-1]["id"])
            eligible = [
                row for row in rows
                if row["post_url"] and duration_eligible(row["raw_metadata"])
            ]
            if eligible:
                results = await asyncio.gather(*(
                    parser._transcribe_and_update_content(
                        str(row["platform_content_id"]), str(row["post_url"]),
                    )
                    for row in eligible
                ), return_exceptions=True)
                errors += sum(isinstance(result, Exception) for result in results)
            processed += len(rows)
            if processed % 500 < 500:
                elapsed = time.monotonic() - started
                logger.info(
                    "Transcript backfill shard=%d progress=%d errors=%d rate=%.2f/s",
                    args.shard, processed, errors, processed / elapsed if elapsed else 0,
                )
    await db.close()
    logger.info("Transcript backfill completed: processed=%d errors=%d", processed, errors)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
