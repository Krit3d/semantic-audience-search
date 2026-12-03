"""Sequential parsed -> validation -> enrichment batch orchestrator."""

import argparse
import asyncio
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text

from src.config.config import load_settings
from src.db.database import Database
from src.utils.logger import setup_logging
from src.workers.enrichment_worker import EnrichmentWorker, InsufficientBalanceError

logger = logging.getLogger(__name__)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-size", type=int, default=3500)
    parser.add_argument("--validation-chunk", type=int, default=500)
    parser.add_argument("--poll-seconds", type=int, default=60)
    parser.add_argument("--between-batches-seconds", type=int, default=15)
    parser.add_argument("--once", action="store_true")
    return parser.parse_args()


async def pending_batch(db: Database) -> int | None:
    async with db.async_session() as session:
        row = (await session.execute(text("""
            SELECT a.processing_batch
            FROM accounts a
            WHERE a.platform = 'INSTAGRAM' AND a.status = 'verified'
              AND a.processing_batch IS NOT NULL
              AND EXISTS (
                  SELECT 1 FROM content c
                  WHERE c.account_id = a.id AND c.is_enriched = FALSE
              )
            GROUP BY a.processing_batch
            ORDER BY a.processing_batch
            LIMIT 1
        """))).first()
    return int(row[0]) if row else None


async def parsed_count(db: Database) -> int:
    async with db.async_session() as session:
        return int((await session.execute(text(
            "SELECT COUNT(*) FROM accounts WHERE platform = 'INSTAGRAM' AND status = 'parsed'"
        ))).scalar_one())


async def batch_stats(db: Database, batch_id: int) -> dict[str, int]:
    async with db.async_session() as session:
        row = (await session.execute(text("""
            SELECT COUNT(*) AS accounts,
              COUNT(*) FILTER (WHERE status = 'verified') AS verified,
              COUNT(*) FILTER (WHERE status = 'rejected') AS rejected,
              COUNT(*) FILTER (
                  WHERE status = 'verified' AND EXISTS (
                      SELECT 1 FROM content c
                      WHERE c.account_id = accounts.id AND c.is_enriched = FALSE
                  )
              ) AS remaining
            FROM accounts WHERE processing_batch = :batch_id
        """), {"batch_id": batch_id})).mappings().one()
    return {key: int(value) for key, value in row.items()}


async def run_validation(args: argparse.Namespace, db: Database) -> int:
    command = [
        sys.executable,
        str(PROJECT_ROOT / "scripts" / "validate_scraped_data.py"),
        "--max-accounts", str(args.batch_size),
        "--batch-size", str(args.validation_chunk),
        "--report-path", str(PROJECT_ROOT / "var" / "validation_reports" / "latest_invalid.json"),
    ]
    logger.info("Starting validation of %d parsed accounts", args.batch_size)
    process = await asyncio.create_subprocess_exec(*command)
    return_code = await process.wait()
    if return_code != 0:
        raise RuntimeError(f"Validator exited with code {return_code}")
    async with db.async_session() as session:
        batch_id = (await session.execute(text(
            "SELECT COALESCE(MAX(processing_batch), 0) FROM accounts"
        ))).scalar_one()
    if not batch_id:
        raise RuntimeError("Validator completed without assigning processing_batch")
    return int(batch_id)


def write_report(report: dict[str, Any]) -> None:
    report_dir = PROJECT_ROOT / "var" / "pipeline_reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    batch_id = report["batch_id"]
    (report_dir / f"batch_{batch_id}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    with (report_dir / "history.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(report, ensure_ascii=False) + "\n")


async def process_batch(args: argparse.Namespace, db: Database, batch_id: int) -> dict[str, Any]:
    started = utc_now()
    before = await batch_stats(db, batch_id)
    settings = load_settings().model_copy(update={"processing_batch_id": batch_id})
    worker = EnrichmentWorker(settings=settings)
    result = await worker.run_until_empty()
    after = await batch_stats(db, batch_id)
    report = {
        "batch_id": batch_id,
        "started_at": started,
        "finished_at": utc_now(),
        "before": before,
        "worker": result,
        "after": after,
        "status": "completed" if after["remaining"] == 0 else "incomplete",
    }
    write_report(report)
    logger.info("Batch report: %s", report)
    return report


async def main(args: argparse.Namespace) -> int:
    settings = load_settings()
    setup_logging(settings.log_level)
    lock_path = PROJECT_ROOT / "var" / "batch_pipeline_orchestrator.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        logger.error("Another orchestrator instance is already running")
        return 2
    os.close(lock_fd)
    db = Database(settings.db_url)
    try:
        while True:
            batch_id = await pending_batch(db)
            if batch_id is None and await parsed_count(db) >= args.batch_size:
                try:
                    batch_id = await run_validation(args, db)
                except RuntimeError as exc:
                    logger.error("Validation failed; retrying after pause: %s", exc)
                    if args.once:
                        return 1
                    await asyncio.sleep(args.poll_seconds)
                    continue
            if batch_id is None:
                if args.once:
                    logger.info("No complete parsed batch and no pending enrichment batches")
                    return 0
                await asyncio.sleep(args.poll_seconds)
                continue

            try:
                report = await process_batch(args, db, batch_id)
            except InsufficientBalanceError as exc:
                stats = await batch_stats(db, batch_id)
                write_report({
                    "batch_id": batch_id,
                    "finished_at": utc_now(),
                    "after": stats,
                    "status": "paused_insufficient_balance",
                    "error": str(exc),
                })
                logger.error(
                    "Enrichment paused for batch %d due to insufficient balance; manual restart required",
                    batch_id,
                )
                return 3
            if args.once:
                return 0 if report["status"] == "completed" else 1
            await asyncio.sleep(args.between_batches_seconds)
    finally:
        await db.close()
        lock_path.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(parse_args())))
