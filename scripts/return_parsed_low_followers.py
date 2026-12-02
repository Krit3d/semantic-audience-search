"""Return parsed low-follower Instagram accounts to rejected in small transactions."""

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text
from src.config.config import load_settings
from src.db.database import Database

BATCH_SIZE = 2000


async def main() -> None:
    settings = load_settings()
    db = Database(settings.db_url, pool_size=1, max_overflow=0)
    total = 0
    try:
        while True:
            async with db.async_session() as session:
                result = await session.execute(text("""
                    WITH selected AS (
                        SELECT id FROM accounts
                        WHERE platform = 'INSTAGRAM'
                          AND status IN ('business', 'parsed', 'failed', 'processing', 'community', 'invalid', 'manual', 'without_transcription')
                          AND subscribers_count BETWEEN 1 AND 5000
                        ORDER BY id
                        LIMIT :limit
                        FOR UPDATE SKIP LOCKED
                    )
                    UPDATE accounts a
                    SET status = 'rejected', processing_batch = NULL, updated_at = NOW()
                    FROM selected
                    WHERE a.id = selected.id
                    RETURNING a.id
                """), {"limit": BATCH_SIZE})
                count = len(result.all())
                await session.commit()
            if count == 0:
                break
            total += count
            print(f"Returned to rejected: {total}", flush=True)
            await asyncio.sleep(0.05)
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
