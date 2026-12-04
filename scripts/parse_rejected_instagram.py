"""Run the full standard creator pipeline for rejected Instagram accounts.

Only the source queue and lower follower bound differ from the regular pipeline.
Posts, contacts, spidering, transcripts and business/community classification all
use the existing production implementation. No processing_batch is assigned here.
"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text

from src.config.config import load_settings
from src.db.database import Database
from src.parser.creators.coordinator import CreatorsCoordinator
from src.parser.creators.sc_client import ScrapeCreatorsClient
from src.utils.logger import setup_logging

logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunk", type=int, default=1)
    parser.add_argument("--chunks", type=int, default=1)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--wave-size", type=int, default=500)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--count-only", action="store_true")
    args = parser.parse_args()
    if args.chunks < 1 or not 1 <= args.chunk <= args.chunks:
        parser.error("Require 1 <= chunk <= chunks")
    if args.concurrency < 1 or args.wave_size < 1 or args.limit < 0:
        parser.error("Invalid concurrency, wave size or limit")
    return args


async def claim_wave(db: Database, args: argparse.Namespace, cursor: int, wave_limit: int):
    for attempt in range(1, 6):
        try:
            async with db.async_session() as session:
                rows = (await session.execute(text("""
                    SELECT id, username FROM accounts
                    WHERE platform = 'INSTAGRAM' AND status = 'rejected'
                      AND subscribers_count BETWEEN 1 AND 5000
                      AND id > :cursor
                      AND (:chunks = 1 OR id % :chunks = :remainder)
                    ORDER BY id LIMIT :limit
                """), {
                    "cursor": cursor, "chunks": args.chunks,
                    "remainder": args.chunk - 1, "limit": wave_limit,
                })).mappings().all()
                if not rows:
                    return cursor, None
                next_cursor = int(rows[-1]["id"])
                claimed = (await session.execute(text("""
                    UPDATE accounts
                    SET status = 'processing', processing_batch = NULL, updated_at = NOW()
                    WHERE id = ANY(CAST(:ids AS bigint[]))
                      AND platform = 'INSTAGRAM' AND status = 'rejected'
                      AND subscribers_count BETWEEN 1 AND 5000
                    RETURNING id, username
                """), {"ids": [int(row["id"]) for row in rows]})).mappings().all()
                await session.commit()
                return next_cursor, claimed
        except Exception as exc:
            if attempt == 5:
                raise
            delay = 2 ** (attempt - 1)
            logger.warning("Claim wave failed on attempt %d/5 (%s); retrying in %ds", attempt, type(exc).__name__, delay)
            await asyncio.sleep(delay)
    raise RuntimeError("unreachable")


async def main(args: argparse.Namespace) -> int:
    base_settings = load_settings()
    setup_logging(base_settings.log_level)
    settings = base_settings.model_copy(update={
        "creators_allow_low_followers": True,
        "creators_concurrency": args.concurrency,
    })
    db = Database(settings.db_url)
    coordinator = CreatorsCoordinator(
        db=db, settings=settings, platform="INSTAGRAM",
    )
    if args.count_only:
        async with db.async_session() as session:
            total = (await session.execute(text("""
                SELECT COUNT(*) FROM accounts
                WHERE platform = 'INSTAGRAM' AND status = 'rejected'
                  AND subscribers_count BETWEEN 1 AND 5000
                  AND (:chunks = 1 OR id % :chunks = :remainder)
            """), {"chunks": args.chunks, "remainder": args.chunk - 1})).scalar_one()
        logger.info("Rejected low-follower candidates in chunk %d/%d: %d", args.chunk, args.chunks, total)
        await coordinator.close()
        await db.close()
        return 0
    cursor = 0
    processed = 0
    try:
        async with ScrapeCreatorsClient(settings) as client:
            while args.limit == 0 or processed < args.limit:
                wave_limit = min(args.wave_size, args.limit - processed) if args.limit else args.wave_size
                cursor, claimed = await claim_wave(db, args, cursor, wave_limit)
                if claimed is None:
                    break
                if not claimed:
                    continue

                semaphore = asyncio.Semaphore(args.concurrency)
                results = await asyncio.gather(*(
                    coordinator._process_single_account(
                        account_id=int(row["id"]),
                        platform="INSTAGRAM",
                        username=row["username"],
                        semaphore=semaphore,
                        client=client,
                    )
                    for row in claimed
                ), return_exceptions=True)
                errors = sum(isinstance(result, Exception) for result in results)
                processed += len(claimed)

                while client.background_tasks:
                    await asyncio.gather(*list(client.background_tasks), return_exceptions=True)
                logger.info(
                    "Full rejected pipeline chunk=%d processed=%d wave_errors=%d",
                    args.chunk, processed, errors,
                )
    finally:
        await coordinator.close()
        await db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(parse_args())))
