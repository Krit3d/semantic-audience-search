"""Merge two-session profile checks and atomically update strict JSONB fields."""

import argparse
import asyncio
import csv
import glob
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import text

from src.api.services.telegram_contact_metadata import (
    PROFILE_VERIFIED,
    TELEGRAM_CANDIDATES_KEY,
    TELEGRAM_VERIFIED_KEY,
    get_verified_telegram_contacts,
    make_profile_verified_contact,
    metadata_envelope,
    utc_iso,
)
from src.config.config import load_settings
from src.db.database import Database


def _load(patterns: list[str]) -> dict[int, dict[str, dict[str, Any]]]:
    files: set[Path] = set()
    for pattern in patterns:
        files.update(Path(item).resolve() for item in glob.glob(pattern) if Path(item).is_file())
    if not files:
        raise FileNotFoundError("No validation CSV files matched --input")
    latest: dict[tuple[str, str, str], dict[str, Any]] = {}
    for path in sorted(files):
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                key = (row["account_id"], row["telegram_id"], row["resolved_with_session"])
                if key not in latest or row["checked_at"] > latest[key]["checked_at"]:
                    latest[key] = row
    grouped: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    for (account_id, telegram_id, _), row in latest.items():
        group = grouped[int(account_id)].setdefault(telegram_id, {
            "username": row["username"],
            "instagram_username": row.get("instagram_username", ""),
            "best_score": int(row.get("best_score") or 0),
            "evidence": json.loads(row.get("evidence_json") or "[]"),
            "checks": [],
        })
        group["checks"].append(row)
        if int(row.get("best_score") or 0) > group["best_score"]:
            group["best_score"] = int(row["best_score"])
            group["evidence"] = json.loads(row.get("evidence_json") or "[]")
    return grouped


def _verified_contact(telegram_id: str, candidate: dict[str, Any]) -> tuple[dict[str, Any] | None, str, str]:
    checks = candidate["checks"]
    verified = [row for row in checks if row["profile_status"] == "session_profile_verified"]
    sessions = {row["resolved_with_session"] for row in verified}
    usernames = {row["username"].lower() for row in verified}
    if len(sessions) >= 2 and len(usernames) == 1 and usernames == {candidate["username"].lower()}:
        strong = sorted(
            (item for item in candidate["evidence"] if isinstance(item.get("score"), int) and item.get("role") in {"personal", "manager", "direct"}),
            key=lambda item: item["score"], reverse=True,
        )
        if strong and strong[0]["score"] >= 85:
            contact = make_profile_verified_contact(
                telegram_id=int(telegram_id), username=candidate["username"], role=strong[0]["role"],
                evidence=candidate["evidence"], session_count=len(sessions),
            )
            return contact, PROFILE_VERIFIED, "two_session_profile_resolution"
        return None, "unverified", "insufficient_evidence"
    if verified and any(row["profile_status"] == "rejected" for row in checks):
        return None, "unverified", "session_result_conflict"
    rejected = [row for row in checks if row["profile_status"] == "rejected"]
    if rejected:
        return None, "rejected", rejected[0]["reason"]
    reasons = sorted({row["reason"] for row in checks})
    return None, "unverified", "|".join(reasons) or "insufficient_independent_sessions"


def build_updates(grouped: dict[int, dict[str, dict[str, Any]]]) -> dict[int, dict[str, Any]]:
    result = {}
    for account_id, candidates in grouped.items():
        verified = []
        review = []
        for telegram_id, candidate in sorted(candidates.items(), key=lambda item: int(item[0])):
            contact, status, reason = _verified_contact(telegram_id, candidate)
            if contact is not None:
                verified.append(contact)
            review.append({
                "telegram_id": telegram_id,
                "username": candidate["username"],
                "status": status,
                "reason": reason,
                "best_score": candidate["best_score"],
                "evidence": candidate["evidence"],
                "sessions_checked": len({row["resolved_with_session"] for row in candidate["checks"]}),
            })
        result[account_id] = {"verified": verified, "candidates": review}
    return result


async def run(args: argparse.Namespace) -> int:
    if args.apply and (not args.backup_file or not Path(args.backup_file).is_file()):
        raise ValueError("--apply requires an existing --backup-file")
    updates = build_updates(_load(args.input))
    report = {
        "mode": "apply" if args.apply else "dry_run",
        "accounts": len(updates),
        "accounts_with_verified_contacts": sum(bool(item["verified"]) for item in updates.values()),
        "verified_contacts": sum(len(item["verified"]) for item in updates.values()),
        "candidate_contacts": sum(len(item["candidates"]) for item in updates.values()),
        "updated_account_ids": [],
    }
    if args.apply:
        settings = load_settings()
        db = Database(settings.db_url, echo=False)
        statement = text("""
            UPDATE accounts
            SET raw_metadata = jsonb_set(
                jsonb_set(
                    COALESCE(raw_metadata, '{}'::jsonb),
                    '{telegram_contact_candidates}', CAST(:candidates AS jsonb), true
                ),
                '{telegram_verified_contacts}', CAST(:verified AS jsonb), true
            )
            WHERE id = :account_id AND platform = 'INSTAGRAM' AND status = 'verified'
        """)
        try:
            for account_id, payload in sorted(updates.items()):
                async with db.async_session() as session:
                    locked = (await session.execute(
                        text("SELECT raw_metadata FROM accounts WHERE id = :account_id FOR UPDATE"),
                        {"account_id": account_id},
                    )).mappings().first()
                    if locked is None:
                        continue
                    existing = get_verified_telegram_contacts(locked.get("raw_metadata"))
                    by_id = {item["telegram_id"]: item for item in existing}
                    for contact in payload["verified"]:
                        previous = by_id.get(contact["telegram_id"])
                        if previous is None or previous["status"] == PROFILE_VERIFIED:
                            by_id[contact["telegram_id"]] = contact
                    merged = sorted(by_id.values(), key=lambda item: (item["role"] != "personal", item["username"]))
                    now = utc_iso()
                    result = await session.execute(statement, {
                        "account_id": account_id,
                        "candidates": json.dumps(metadata_envelope(payload["candidates"], updated_at=now), ensure_ascii=False),
                        "verified": json.dumps(metadata_envelope(merged, updated_at=now), ensure_ascii=False),
                    })
                    if result.rowcount == 1:
                        report["updated_account_ids"].append(account_id)
                    await session.commit()
        finally:
            await db.close()
    report["updated_accounts"] = len(report["updated_account_ids"])
    output = Path(args.report).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", action="append", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup-file", help="Required existing backup when --apply is used")
    parser.add_argument("--report", default="var/lib/telegram_verified_apply_report.json")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run(parse_args())))
