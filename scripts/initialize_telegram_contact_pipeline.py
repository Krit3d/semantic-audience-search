"""Build or refresh the SQLite work queue without modifying PostgreSQL."""

from __future__ import annotations

import argparse
import asyncio
import csv
import glob
import json
import sys
from datetime import timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text

from scripts.discover_telegram_personal_contacts import extract_account_seeds
from src.api.services.telegram_contact_store import TelegramContactStore
from src.config.config import load_settings
from src.db.database import Database


def _files(patterns: list[str], *, coverage: bool) -> list[Path]:
    return sorted({
        Path(item).resolve()
        for pattern in patterns for item in glob.glob(pattern)
        if Path(item).is_file() and Path(item).name.endswith(".coverage.csv") == coverage
    })


def import_legacy(store: TelegramContactStore, contact_patterns: list[str], coverage_patterns: list[str]) -> dict[str, int]:
    stats = {"coverage_rows": 0, "contact_rows": 0, "direct_requeued": 0}
    for path in _files(coverage_patterns, coverage=True):
        with path.open(encoding="utf-8", newline="") as handle:
            rows = []
            for row in csv.DictReader(handle):
                status = row["status"] if row["status"] in {"completed", "no_seeds"} else "pending"
                rows.append((int(row["account_id"]), status, row.get("error") or ""))
            store.mark_account_statuses(rows)
            stats["coverage_rows"] += len(rows)
    requeue: list[tuple[int, str, str]] = []
    for path in _files(contact_patterns, coverage=False):
        with path.open(encoding="utf-8", newline="") as handle:
            contacts = []
            weak_direct = []
            for row in csv.DictReader(handle):
                evidence = json.loads(row.get("evidence_json") or "[]")
                contacts.append({
                    "account_id": int(row["account_id"]),
                    "telegram_id": int(row["telegram_id"]),
                    "username": row["username"].lower(),
                    "best_score": int(row.get("best_score") or 0),
                    "roles": row.get("roles") or "",
                    "evidence_json": json.dumps(evidence, ensure_ascii=False),
                    "discovered_by": row.get("resolved_with_session") or "legacy",
                })
                if any(item.get("channel_id") is None and int(item.get("score") or 0) < 85 for item in evidence):
                    weak_direct.append((int(row["account_id"]), int(row["telegram_id"])))
            store.upsert_contacts(contacts)
            stats["contact_rows"] += len(contacts)
            for account_id, telegram_id in weak_direct:
                current_score = store.contact_best_score(account_id, telegram_id)
                if current_score is None or current_score < 85:
                    requeue.append((account_id, "pending", ""))
                    stats["direct_requeued"] += 1
    store.mark_account_statuses(requeue)
    return stats


async def run(args: argparse.Namespace) -> int:
    store = TelegramContactStore(args.store)
    db = Database(load_settings().db_url, echo=False)
    all_handles: set[str] = set()
    authors = 0
    last_id = 0
    try:
        while True:
            async with db.async_session() as session:
                await session.execute(text("SET TRANSACTION READ ONLY"))
                result = await session.execute(text("""
                    SELECT a.id, a.username, a.raw_metadata,
                           EXISTS(
                               SELECT 1 FROM user_shortlists s
                               WHERE s.account_id=a.id AND s.is_shortlisted
                           ) AS shortlisted
                    FROM accounts a
                    WHERE a.platform='INSTAGRAM' AND a.status='verified' AND a.id > :last_id
                    ORDER BY a.id LIMIT :batch_size
                """), {"last_id": last_id, "batch_size": args.batch_size})
                rows = result.mappings().all()
            if not rows:
                break
            batch = []
            for row in rows:
                last_id = int(row["id"])
                seeds = extract_account_seeds(row["raw_metadata"])
                serialized = [{"handle": seed.handle, "source": seed.source} for seed in seeds]
                all_handles.update(seed.handle.strip().lstrip("@").lower() for seed in seeds)
                batch.append({
                    "account_id": last_id,
                    "username": row["username"] or "",
                    "shortlisted": bool(row["shortlisted"]),
                    "seeds": serialized,
                    "status": "no_seeds" if not serialized else "pending",
                })
            store.upsert_accounts(batch)
            authors += len(batch)
            print(f"AUTHORS_IMPORTED={authors}", flush=True)

        legacy = import_legacy(store, args.legacy_contacts, args.legacy_coverage)
        descriptions = 0
        if not args.skip_descriptions:
            last_id = 0
            while True:
                async with db.async_session() as session:
                    await session.execute(text("SET TRANSACTION READ ONLY"))
                    result = await session.execute(text("""
                        SELECT id, username, description, updated_at FROM accounts
                        WHERE platform='TELEGRAM' AND username IS NOT NULL AND id > :last_id
                        ORDER BY id LIMIT :batch_size
                    """), {"last_id": last_id, "batch_size": args.batch_size})
                    rows = result.mappings().all()
                if not rows:
                    break
                batch = []
                for row in rows:
                    last_id = int(row["id"])
                    handle = row["username"].lower().lstrip("@")
                    description = row.get("description") or ""
                    if handle not in all_handles or not description:
                        continue
                    updated_at = row.get("updated_at")
                    if updated_at is not None and updated_at.tzinfo is None:
                        updated_at = updated_at.replace(tzinfo=timezone.utc)
                    batch.append({
                        "handle": handle, "channel_id": last_id, "description": description,
                        "updated_at": updated_at.timestamp() if updated_at else None,
                    })
                store.put_descriptions(batch)
                descriptions += len(batch)
                print(f"DESCRIPTIONS_IMPORTED={descriptions}", flush=True)
        print(json.dumps({
            "authors": authors, "unique_seed_handles": len(all_handles),
            "descriptions": descriptions, "legacy": legacy, "stats": store.stats(),
        }, ensure_ascii=False, indent=2))
    finally:
        await db.close()
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--batch-size", type=int, default=5000)
    parser.add_argument("--skip-descriptions", action="store_true")
    parser.add_argument(
        "--legacy-contacts", action="append", default=[],
        help="Glob; may be repeated. Empty files are ignored.",
    )
    parser.add_argument("--legacy-coverage", action="append", default=[])
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
