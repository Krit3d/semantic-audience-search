"""Crash-safe SQLite staging, cache and work leases for Telegram contacts.

Telethon access hashes are persisted only in the session-scoped resolve cache
and are never shared across accounts. SQLite WAL permits independent worker
processes; short IMMEDIATE transactions
make account and validation claims atomic.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from src.parser.creators.core.contacts import is_valid_telegram_handle, normalize_telegram_handle


class TelegramContactStore:
    def __init__(self, path: str | Path, *, clock=time.time) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    account_id INTEGER PRIMARY KEY,
                    instagram_username TEXT NOT NULL DEFAULT '',
                    shortlisted INTEGER NOT NULL DEFAULT 0,
                    seeds_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'pending',
                    error TEXT NOT NULL DEFAULT '',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    lease_owner TEXT,
                    lease_until REAL,
                    applied_at REAL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS accounts_claim_idx
                    ON accounts(status, shortlisted DESC, account_id);
                CREATE TABLE IF NOT EXISTS contacts (
                    account_id INTEGER NOT NULL,
                    telegram_id INTEGER NOT NULL,
                    username TEXT NOT NULL,
                    best_score INTEGER NOT NULL,
                    roles TEXT NOT NULL DEFAULT '',
                    evidence_json TEXT NOT NULL,
                    discovered_by TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(account_id, telegram_id)
                );
                CREATE INDEX IF NOT EXISTS contacts_validation_idx
                    ON contacts(best_score, account_id, telegram_id);
                CREATE TABLE IF NOT EXISTS validations (
                    account_id INTEGER NOT NULL,
                    telegram_id INTEGER NOT NULL,
                    session_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    checked_at REAL NOT NULL,
                    PRIMARY KEY(account_id, telegram_id, session_name)
                );
                CREATE INDEX IF NOT EXISTS validations_session_idx
                    ON validations(account_id, telegram_id, status, session_name);
                CREATE TABLE IF NOT EXISTS validation_leases (
                    account_id INTEGER NOT NULL,
                    telegram_id INTEGER NOT NULL,
                    owner TEXT NOT NULL,
                    lease_until REAL NOT NULL,
                    PRIMARY KEY(account_id, telegram_id)
                );
                CREATE TABLE IF NOT EXISTS channel_cache (
                    handle TEXT PRIMARY KEY,
                    channel_id INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS entity_cache (
                    handle TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    telegram_id INTEGER,
                    username TEXT,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS session_entity_cache (
                    session_name TEXT NOT NULL,
                    handle TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    telegram_id INTEGER,
                    username TEXT,
                    access_hash INTEGER,
                    broadcast INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY(session_name, handle)
                );
                CREATE TABLE IF NOT EXISTS channel_descriptions (
                    handle TEXT PRIMARY KEY,
                    channel_id INTEGER NOT NULL,
                    description TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
            """)

    @staticmethod
    def _account(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["account_id"]),
            "username": row["instagram_username"],
            "shortlisted": bool(row["shortlisted"]),
            "seeds": json.loads(row["seeds_json"]),
            "attempts": int(row["attempts"]),
        }

    def upsert_accounts(self, accounts: list[dict[str, Any]]) -> None:
        now = self.clock()
        rows = [(
            int(account["account_id"]), account.get("username") or "",
            int(bool(account.get("shortlisted"))),
            json.dumps(account.get("seeds") or [], ensure_ascii=False),
            account.get("status") or "pending", now,
        ) for account in accounts]
        with self._connect() as connection:
            connection.executemany("""
                INSERT INTO accounts(account_id, instagram_username, shortlisted, seeds_json, status, updated_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id) DO UPDATE SET
                    instagram_username=excluded.instagram_username,
                    shortlisted=excluded.shortlisted,
                    seeds_json=excluded.seeds_json,
                    status=CASE
                        WHEN accounts.seeds_json != excluded.seeds_json THEN excluded.status
                        WHEN accounts.status IN ('completed', 'no_seeds') THEN accounts.status
                        ELSE excluded.status
                    END,
                    applied_at=CASE
                        WHEN accounts.seeds_json != excluded.seeds_json THEN NULL
                        ELSE accounts.applied_at
                    END,
                    updated_at=excluded.updated_at
            """, rows)

    def upsert_account(
        self, account_id: int, username: str, shortlisted: bool, seeds: list[dict[str, Any]],
        *, status: str = "pending",
    ) -> None:
        self.upsert_accounts([{
            "account_id": account_id, "username": username,
            "shortlisted": shortlisted, "seeds": seeds, "status": status,
        }])

    def mark_account_statuses(self, rows: list[tuple[int, str, str]]) -> None:
        if not rows:
            return
        now = self.clock()
        with self._connect() as connection:
            connection.executemany("""
                UPDATE accounts SET status=?, error=?, lease_owner=NULL, lease_until=NULL, updated_at=?
                WHERE account_id=?
            """, [(status, error, now, account_id) for account_id, status, error in rows])

    def mark_account_status(self, account_id: int, status: str, error: str = "") -> None:
        self.mark_account_statuses([(account_id, status, error)])

    def claim_account(self, owner: str, *, lease_seconds: float = 21600.0) -> dict[str, Any] | None:
        now = self.clock()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("""
                SELECT * FROM accounts
                WHERE status='pending'
                  AND (lease_until IS NULL OR lease_until < ?)
                ORDER BY shortlisted DESC, account_id ASC
                LIMIT 1
            """, (now,)).fetchone()
            if row is None:
                connection.commit()
                return None
            connection.execute("""
                UPDATE accounts SET lease_owner=?, lease_until=?, attempts=attempts+1, updated_at=?
                WHERE account_id=?
            """, (owner, now + lease_seconds, now, int(row["account_id"])))
            connection.commit()
            return self._account(row)

    def release_account(self, account_id: int, owner: str) -> None:
        with self._connect() as connection:
            connection.execute("""
                UPDATE accounts SET lease_owner=NULL, lease_until=NULL, updated_at=?
                WHERE account_id=? AND lease_owner=?
            """, (self.clock(), account_id, owner))

    def upsert_contacts(self, contacts: list[dict[str, Any]]) -> None:
        if not contacts:
            return
        now = self.clock()
        rows = []
        for contact in contacts:
            username = normalize_telegram_handle(str(contact["username"]))
            if (
                int(contact["account_id"]) <= 0 or int(contact["telegram_id"]) <= 0
                or not is_valid_telegram_handle(username)
            ):
                continue
            rows.append((
                int(contact["account_id"]), int(contact["telegram_id"]), username,
                int(contact["best_score"]), contact["roles"], contact["evidence_json"],
                contact["discovered_by"], now,
            ))
        if not rows:
            return
        with self._connect() as connection:
            connection.executemany("""
                INSERT INTO contacts(
                    account_id, telegram_id, username, best_score, roles,
                    evidence_json, discovered_by, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id, telegram_id) DO UPDATE SET
                    username=CASE WHEN excluded.best_score >= contacts.best_score
                        THEN excluded.username ELSE contacts.username END,
                    best_score=MAX(contacts.best_score, excluded.best_score),
                    roles=CASE WHEN excluded.best_score >= contacts.best_score
                        THEN excluded.roles ELSE contacts.roles END,
                    evidence_json=CASE WHEN excluded.best_score >= contacts.best_score
                        THEN excluded.evidence_json ELSE contacts.evidence_json END,
                    discovered_by=CASE WHEN excluded.best_score >= contacts.best_score
                        THEN excluded.discovered_by ELSE contacts.discovered_by END,
                    updated_at=CASE WHEN excluded.best_score >= contacts.best_score
                        THEN excluded.updated_at ELSE contacts.updated_at END
            """, rows)

    def upsert_contact(self, contact: dict[str, Any]) -> None:
        self.upsert_contacts([contact])

    def contact_best_score(self, account_id: int, telegram_id: int) -> int | None:
        with self._connect() as connection:
            row = connection.execute("""
                SELECT best_score FROM contacts WHERE account_id=? AND telegram_id=?
            """, (account_id, telegram_id)).fetchone()
        return int(row["best_score"]) if row is not None else None

    def cache_channel(self, handle: str, channel_id: int, payload: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO channel_cache(handle, channel_id, payload_json, updated_at)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(handle) DO UPDATE SET
                    channel_id=excluded.channel_id,
                    payload_json=excluded.payload_json,
                    updated_at=excluded.updated_at
            """, (handle.lower(), channel_id, json.dumps(payload, ensure_ascii=False), self.clock()))

    def cached_channel(self, handle: str, *, max_age_seconds: float) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM channel_cache WHERE handle=?", (handle.lower(),),
            ).fetchone()
        if row is None or self.clock() - float(row["updated_at"]) > max_age_seconds:
            return None
        return json.loads(row["payload_json"])

    def cache_entity(self, handle: str, kind: str, telegram_id: int | None, username: str | None) -> None:
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO entity_cache(handle, kind, telegram_id, username, updated_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(handle) DO UPDATE SET
                    kind=excluded.kind, telegram_id=excluded.telegram_id,
                    username=excluded.username, updated_at=excluded.updated_at
            """, (handle.lower(), kind, telegram_id, username, self.clock()))

    def cached_entity(self, handle: str, *, max_age_seconds: float) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM entity_cache WHERE handle=?", (handle.lower(),),
            ).fetchone()
        if row is None or self.clock() - float(row["updated_at"]) > max_age_seconds:
            return None
        return dict(row)

    def cache_session_entity(
        self,
        session_name: str,
        handle: str,
        kind: str,
        telegram_id: int | None,
        username: str | None,
        access_hash: int | None,
        *,
        broadcast: bool = False,
    ) -> None:
        """Persist one session's resolution forever; hashes never cross sessions."""
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO session_entity_cache(
                    session_name, handle, kind, telegram_id, username,
                    access_hash, broadcast, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_name, handle) DO UPDATE SET
                    kind=excluded.kind, telegram_id=excluded.telegram_id,
                    username=excluded.username, access_hash=excluded.access_hash,
                    broadcast=excluded.broadcast, updated_at=excluded.updated_at
            """, (
                session_name, handle.lower(), kind, telegram_id, username,
                access_hash, int(broadcast), self.clock(),
            ))

    def cached_session_entity(self, session_name: str, handle: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("""
                SELECT * FROM session_entity_cache WHERE session_name=? AND handle=?
            """, (session_name, handle.lower())).fetchone()
        return dict(row) if row is not None else None

    def put_descriptions(self, descriptions: list[dict[str, Any]]) -> None:
        rows = [(
            item["handle"].lower(), int(item["channel_id"]), item["description"],
            float(item.get("updated_at") or self.clock()),
        ) for item in descriptions if item.get("description")]
        if not rows:
            return
        with self._connect() as connection:
            connection.executemany("""
                INSERT INTO channel_descriptions(handle, channel_id, description, updated_at)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(handle) DO UPDATE SET
                    channel_id=excluded.channel_id, description=excluded.description,
                    updated_at=excluded.updated_at
            """, rows)

    def put_description(self, handle: str, channel_id: int, description: str) -> None:
        self.put_descriptions([{"handle": handle, "channel_id": channel_id, "description": description}])

    def description(self, handle: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM channel_descriptions WHERE handle=?", (handle.lower(),),
            ).fetchone()
        return dict(row) if row is not None else None

    def claim_validation(
        self, owner: str, *, lease_seconds: float = 3600.0,
    ) -> dict[str, Any] | None:
        now = self.clock()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("""
                SELECT c.* FROM contacts c
                JOIN accounts a ON a.account_id=c.account_id
                WHERE c.best_score >= 85 AND c.username <> ''
                  AND (c.roles LIKE '%personal%' OR c.roles LIKE '%manager%' OR c.roles LIKE '%direct%')
                  AND a.applied_at IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM validations v
                      WHERE v.account_id=c.account_id AND v.telegram_id=c.telegram_id
                        AND v.session_name=?
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM validations v
                      WHERE v.account_id=c.account_id AND v.telegram_id=c.telegram_id
                        AND v.status='rejected'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM validations v
                      WHERE v.account_id=c.account_id AND v.telegram_id=c.telegram_id
                        AND v.status='session_profile_verified'
                      GROUP BY v.account_id, v.telegram_id
                      HAVING COUNT(DISTINCT v.session_name) >= 2
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM validations v
                      WHERE v.account_id=c.account_id
                        AND v.status='session_profile_verified'
                      GROUP BY v.account_id, v.telegram_id
                      HAVING COUNT(DISTINCT v.session_name) >= 2
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM validation_leases l
                      WHERE l.account_id=c.account_id AND l.telegram_id=c.telegram_id
                        AND l.lease_until >= ?
                  )
                ORDER BY a.shortlisted DESC, c.best_score DESC, c.account_id, c.telegram_id
                LIMIT 1
            """, (owner, now)).fetchone()
            if row is None:
                connection.commit()
                return None
            connection.execute("""
                INSERT INTO validation_leases(account_id, telegram_id, owner, lease_until)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(account_id, telegram_id) DO UPDATE SET
                    owner=excluded.owner, lease_until=excluded.lease_until
            """, (int(row["account_id"]), int(row["telegram_id"]), owner, now + lease_seconds))
            connection.commit()
            return dict(row)

    def complete_validation(
        self, contact: dict[str, Any], session_name: str,
        status: str, entity_type: str, reason: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                INSERT INTO validations(
                    account_id, telegram_id, session_name, status, entity_type, reason, checked_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id, telegram_id, session_name) DO UPDATE SET
                    status=excluded.status, entity_type=excluded.entity_type,
                    reason=excluded.reason, checked_at=excluded.checked_at
            """, (
                int(contact["account_id"]), int(contact["telegram_id"]), session_name,
                status, entity_type, reason, self.clock(),
            ))
            connection.execute(
                "DELETE FROM validation_leases WHERE account_id=? AND telegram_id=? AND owner=?",
                (int(contact["account_id"]), int(contact["telegram_id"]), session_name),
            )
            if status == "session_profile_verified":
                connection.execute("""
                    UPDATE accounts SET applied_at=NULL, updated_at=?
                    WHERE account_id=? AND applied_at IS NOT NULL
                """, (self.clock(), int(contact["account_id"])))
            connection.commit()

    def record_discovery_validation(self, contact: dict[str, Any], session_name: str) -> bool:
        """Reuse a fresh discovery entity without another resolve or stealing leases."""
        now = self.clock()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute("""
                INSERT OR IGNORE INTO validations(
                    account_id, telegram_id, session_name, status, entity_type, reason, checked_at
                ) VALUES(?, ?, ?, 'session_profile_verified', 'user', 'discovery_entity_reuse', ?)
            """, (
                int(contact["account_id"]), int(contact["telegram_id"]), session_name, now,
            ))
            inserted = cursor.rowcount == 1
            connection.execute("""
                DELETE FROM validation_leases
                WHERE account_id=? AND telegram_id=? AND owner=?
            """, (int(contact["account_id"]), int(contact["telegram_id"]), session_name))
            if inserted:
                verified_sessions = connection.execute("""
                    SELECT COUNT(DISTINCT session_name) FROM validations
                    WHERE account_id=? AND telegram_id=? AND status='session_profile_verified'
                """, (int(contact["account_id"]), int(contact["telegram_id"]))).fetchone()[0]
                if int(verified_sessions) >= 2:
                    connection.execute("""
                        UPDATE accounts SET applied_at=NULL, updated_at=?
                        WHERE account_id=? AND applied_at IS NOT NULL
                    """, (now, int(contact["account_id"])))
            connection.commit()
            return inserted

    def release_validation(self, contact: dict[str, Any], owner: str) -> None:
        with self._connect() as connection:
            connection.execute("""
                DELETE FROM validation_leases
                WHERE account_id=? AND telegram_id=? AND owner=?
            """, (int(contact["account_id"]), int(contact["telegram_id"]), owner))

    def ready_validations(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute("""
                SELECT c.*, a.instagram_username,
                       v.session_name, v.status, v.entity_type, v.reason, v.checked_at
                FROM contacts c
                JOIN accounts a ON a.account_id=c.account_id
                JOIN validations v ON v.account_id=c.account_id AND v.telegram_id=c.telegram_id
                WHERE a.applied_at IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM validations rejected
                      WHERE rejected.account_id=c.account_id AND rejected.telegram_id=c.telegram_id
                        AND rejected.status='rejected'
                  )
                  AND EXISTS (
                      SELECT 1 FROM validations verified
                      WHERE verified.account_id=c.account_id AND verified.telegram_id=c.telegram_id
                        AND verified.status='session_profile_verified'
                      GROUP BY verified.account_id, verified.telegram_id
                      HAVING COUNT(DISTINCT verified.session_name) >= 2
                  )
                ORDER BY c.account_id, c.telegram_id, v.session_name
            """).fetchall()
            return [dict(row) for row in rows]

    def mark_applied(self, account_ids: list[int]) -> None:
        if not account_ids:
            return
        with self._connect() as connection:
            connection.executemany(
                "UPDATE accounts SET applied_at=?, updated_at=? WHERE account_id=?",
                [(self.clock(), self.clock(), int(account_id)) for account_id in account_ids],
            )

    def stats(self) -> dict[str, int]:
        with self._connect() as connection:
            result = {"pending": int(connection.execute(
                "SELECT COUNT(*) FROM accounts WHERE status='pending'",
            ).fetchone()[0])}
            for status in ("completed", "no_seeds", "error"):
                result[status] = int(connection.execute(
                    "SELECT COUNT(*) FROM accounts WHERE status=?", (status,),
                ).fetchone()[0])
            result["contacts"] = int(connection.execute("SELECT COUNT(*) FROM contacts").fetchone()[0])
            result["validations"] = int(connection.execute("SELECT COUNT(*) FROM validations").fetchone()[0])
            result["applied"] = int(connection.execute(
                "SELECT COUNT(*) FROM accounts WHERE applied_at IS NOT NULL",
            ).fetchone()[0])
            return result
