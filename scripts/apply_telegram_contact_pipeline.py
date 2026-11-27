"""Apply two-session-verified SQLite contacts in backed-up atomic batches."""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text

from scripts.apply_telegram_verified_contacts import build_updates
from src.api.services.telegram_contact_metadata import (
    PROFILE_VERIFIED,
    get_verified_telegram_contacts,
    metadata_envelope,
    utc_iso,
)
from src.api.services.telegram_contact_store import TelegramContactStore
from src.config.config import load_settings
from src.db.database import Database


def grouped_updates(store: TelegramContactStore) -> dict[int, dict[str, Any]]:
    grouped: dict[int, dict[str, dict[str, Any]]] = {}
    for row in store.ready_validations():
        account_id = int(row["account_id"])
        telegram_id = str(row["telegram_id"])
        candidate = grouped.setdefault(account_id, {}).setdefault(telegram_id, {
            "username": row["username"],
            "instagram_username": row["instagram_username"],
            "best_score": int(row["best_score"]),
            "evidence": json.loads(row["evidence_json"]),
            "checks": [],
        })
        candidate["checks"].append({
            "profile_status": row["status"],
            "resolved_with_session": row["session_name"],
            "username": row["username"],
            "reason": row["reason"],
            "checked_at": str(row["checked_at"]),
        })
    return build_updates(grouped)


async def run(args: argparse.Namespace) -> int:
    store = TelegramContactStore(args.store)
    updates = grouped_updates(store)
    verified_ids = sorted(account_id for account_id, payload in updates.items() if payload["verified"])
    selected = verified_ids[:args.batch_size] if args.batch_size > 0 else verified_ids
    report: dict[str, Any] = {
        "mode": "apply" if args.apply else "dry_run",
        "ready_accounts": len(verified_ids),
        "selected_accounts": len(selected),
        "selected_verified_contacts": sum(len(updates[account_id]["verified"]) for account_id in selected),
    }
    if args.apply and selected:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        backup_dir = Path(args.backup_dir).expanduser().resolve()
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_file = backup_dir / f"telegram-contacts-{timestamp}-{selected[0]}-{selected[-1]}.jsonl.gz"
        db = Database(load_settings().db_url, echo=False)
        statement = text("""
            UPDATE accounts SET raw_metadata=jsonb_set(
                jsonb_set(COALESCE(raw_metadata, '{}'::jsonb), '{telegram_contact_candidates}', CAST(:candidates AS jsonb), true),
                '{telegram_verified_contacts}', CAST(:verified AS jsonb), true
            )
            WHERE id=:account_id AND platform='INSTAGRAM' AND status='verified'
        """)
        try:
            async with db.async_session() as session:
                await session.execute(text("SET TRANSACTION READ ONLY"))
                result = await session.execute(text("""
                    SELECT id, username, platform, status, raw_metadata FROM accounts
                    WHERE id=ANY(CAST(:account_ids AS bigint[])) ORDER BY id
                """), {"account_ids": selected})
                rows = result.mappings().all()
                if len(rows) != len(selected):
                    raise RuntimeError(f"Backup account mismatch: expected {len(selected)}, got {len(rows)}")
                with gzip.open(backup_file, "wt", encoding="utf-8", compresslevel=6) as handle:
                    for row in rows:
                        handle.write(json.dumps(dict(row), ensure_ascii=False) + "\n")

            async with db.async_session() as session:
                now = utc_iso()
                for account_id in selected:
                    locked = (await session.execute(text(
                        "SELECT raw_metadata FROM accounts WHERE id=:account_id FOR UPDATE",
                    ), {"account_id": account_id})).mappings().first()
                    if locked is None:
                        raise RuntimeError(f"Account disappeared before apply: {account_id}")
                    existing = get_verified_telegram_contacts(locked.get("raw_metadata"))
                    by_id = {item["telegram_id"]: item for item in existing}
                    for contact in updates[account_id]["verified"]:
                        previous = by_id.get(contact["telegram_id"])
                        if previous is None or previous["status"] == PROFILE_VERIFIED:
                            by_id[contact["telegram_id"]] = contact
                    merged = sorted(by_id.values(), key=lambda item: (
                        {"direct": 0, "personal": 1, "manager": 2}.get(item["role"], 3), item["username"],
                    ))
                    result = await session.execute(statement, {
                        "account_id": account_id,
                        "candidates": json.dumps(metadata_envelope(updates[account_id]["candidates"], updated_at=now), ensure_ascii=False),
                        "verified": json.dumps(metadata_envelope(merged, updated_at=now), ensure_ascii=False),
                    })
                    if result.rowcount != 1:
                        raise RuntimeError(f"Account update refused: {account_id}")
                await session.commit()
            store.mark_applied(selected)
            report["backup_file"] = str(backup_file)
            report["applied_accounts"] = len(selected)
        finally:
            await db.close()
    else:
        report["applied_accounts"] = 0

    report_path = Path(args.report).expanduser().resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup-dir", default="var/backups/telegram-contact-pipeline")
    parser.add_argument("--report", default="var/lib/telegram-contact-pipeline/apply-report.json")
    return parser.parse_args()


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(asyncio.run(run(parse_args())))
