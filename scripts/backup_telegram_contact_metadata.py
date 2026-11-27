"""Back up raw_metadata for every account targeted by Telegram apply."""

import argparse
import asyncio
import csv
import glob
import gzip
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text

from src.config.config import load_settings
from src.db.database import Database


def _account_ids(patterns: list[str]) -> list[int]:
    result: set[int] = set()
    for pattern in patterns:
        for filename in glob.glob(pattern):
            path = Path(filename)
            if not path.is_file():
                continue
            with path.open(encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    result.add(int(row["account_id"]))
    if not result:
        raise ValueError("No accounts found in validation files")
    return sorted(result)


async def run(args: argparse.Namespace) -> int:
    account_ids = _account_ids(args.input)
    settings = load_settings()
    db = Database(settings.db_url, echo=False)
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = 0
    try:
        async with db.async_session() as session:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            result = await session.execute(text("""
                SELECT id, username, platform, status, raw_metadata
                FROM accounts
                WHERE id = ANY(CAST(:account_ids AS bigint[]))
                ORDER BY id
            """), {"account_ids": account_ids})
            with gzip.open(output, "wt", encoding="utf-8", compresslevel=6) as handle:
                for row in result.mappings():
                    handle.write(json.dumps(dict(row), ensure_ascii=False) + "\n")
                    rows += 1
    finally:
        await db.close()
    if rows != len(account_ids):
        output.unlink(missing_ok=True)
        raise RuntimeError(f"Backup is incomplete: expected {len(account_ids)}, got {rows}")
    print(json.dumps({"backup_file": str(output), "accounts": rows}))
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", action="append", required=True)
    parser.add_argument("--output", required=True)
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
