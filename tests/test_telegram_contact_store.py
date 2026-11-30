import json
from pathlib import Path

from src.api.services.telegram_contact_store import TelegramContactStore


def _contact(account_id: int = 10, telegram_id: int = 20, score: int = 90):
    return {
        "account_id": account_id,
        "telegram_id": telegram_id,
        "username": "author_contact",
        "best_score": score,
        "roles": "direct",
        "evidence_json": json.dumps([{"source_type": "instagram_biography", "score": score, "role": "direct"}]),
        "discovered_by": "one.session",
    }


def test_account_claim_is_exclusive_and_releasable(tmp_path: Path) -> None:
    clock = [1000.0]
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3", clock=lambda: clock[0])
    store.upsert_account(10, "author", True, [{"handle": "author_contact", "source": "instagram_biography"}])

    claimed = store.claim_account("one.session")
    assert claimed and claimed["id"] == 10
    assert store.claim_account("two.session") is None
    store.release_account(10, "one.session")
    assert store.claim_account("two.session")["id"] == 10
    store.mark_account_status(10, "completed")
    assert store.claim_account("three.session") is None


def test_channel_cache_and_entity_cache_honour_ttl(tmp_path: Path) -> None:
    clock = [1000.0]
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3", clock=lambda: clock[0])
    store.cache_channel("channel", 30, {"candidates": []})
    store.cache_entity("missing", "invalid", None, None)
    assert store.cached_channel("channel", max_age_seconds=100) == {"candidates": []}
    assert store.cached_entity("missing", max_age_seconds=100)["kind"] == "invalid"
    clock[0] += 101
    assert store.cached_channel("channel", max_age_seconds=100) is None
    assert store.cached_entity("missing", max_age_seconds=100) is None


def test_validation_requires_two_different_sessions(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    store.upsert_contact(_contact())

    first = store.claim_validation("one.session")
    assert first and first["telegram_id"] == 20
    assert store.claim_validation("two.session") is None
    store.complete_validation(first, "one.session", "session_profile_verified", "user", "ok")

    assert store.claim_validation("one.session") is None
    second = store.claim_validation("two.session")
    assert second and second["telegram_id"] == 20
    store.complete_validation(second, "two.session", "session_profile_verified", "user", "ok")
    assert store.claim_validation("three.session") is None


def test_rejected_best_contact_falls_back_to_next_candidate(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    store.upsert_contact(_contact(telegram_id=20, score=95))
    store.upsert_contact(_contact(telegram_id=30, score=90))

    first = store.claim_validation("one.session")
    store.complete_validation(first, "one.session", "rejected", "invalid", "username_not_found")
    fallback = store.claim_validation("two.session")
    assert fallback and fallback["telegram_id"] == 30


def test_legacy_contact_cannot_downgrade_stronger_evidence(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    store.upsert_contact(_contact(score=90))
    weaker = _contact(score=50)
    weaker["username"] = "stale"
    weaker["evidence_json"] = json.dumps([{"score": 50}])
    store.upsert_contact(weaker)

    assert store.contact_best_score(10, 20) == 90
    claimed = store.claim_validation("one.session")
    assert claimed and claimed["username"] == "author_contact"
    assert json.loads(claimed["evidence_json"])[0]["score"] == 90


def test_changed_seeds_reset_apply_but_unchanged_seeds_preserve_it(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    seeds = [{"handle": "one", "source": "instagram_biography"}]
    store.upsert_account(10, "author", True, seeds)
    store.mark_applied([10])
    store.upsert_account(10, "author", True, seeds)
    assert store.stats()["applied"] == 1

    store.upsert_account(10, "author", True, [{"handle": "two", "source": "channel_about"}])
    assert store.stats()["applied"] == 0


def test_unusable_usernames_are_not_persisted(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    invalid = _contact()
    invalid["username"] = ""
    store.upsert_contact(invalid)
    assert store.stats()["contacts"] == 0

    uppercase = _contact(telegram_id=30)
    uppercase["username"] = "Valid_Contact"
    store.upsert_contact(uppercase)
    claimed = store.claim_validation("one.session")
    assert claimed and claimed["username"] == "valid_contact"


def test_late_successful_validation_reopens_applied_account(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    first = _contact(telegram_id=20)
    second = _contact(telegram_id=30)
    store.upsert_contact(first)
    store.upsert_contact(second)
    store.complete_validation(first, "one.session", "session_profile_verified", "user", "ok")
    store.complete_validation(first, "two.session", "session_profile_verified", "user", "ok")
    store.complete_validation(second, "one.session", "session_profile_verified", "user", "ok")
    store.mark_applied([10])
    assert store.ready_validations() == []

    store.complete_validation(second, "two.session", "session_profile_verified", "user", "ok")
    assert store.stats()["applied"] == 0
    ready = store.ready_validations()
    assert {(row["account_id"], row["telegram_id"]) for row in ready} == {(10, 20), (10, 30)}


def test_discovery_validation_does_not_steal_other_sessions_lease(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    contact = _contact()
    store.upsert_contact(contact)
    leased = store.claim_validation("two.session")
    assert leased is not None
    assert store.record_discovery_validation(contact, "one.session") is True
    assert store.claim_validation("three.session") is None
    store.complete_validation(leased, "two.session", "session_profile_verified", "user", "ok")
    ready = store.ready_validations()
    assert len(ready) == 2
    assert {row["session_name"] for row in ready} == {"one.session", "two.session"}


def test_duplicate_discovery_validation_does_not_reopen_applied_account(tmp_path: Path) -> None:
    store = TelegramContactStore(tmp_path / "pipeline.sqlite3")
    store.upsert_account(10, "author", True, [])
    contact = _contact()
    store.upsert_contact(contact)
    assert store.record_discovery_validation(contact, "one.session") is True
    store.complete_validation(contact, "two.session", "session_profile_verified", "user", "ok")
    store.mark_applied([10])
    assert store.record_discovery_validation(contact, "one.session") is False
    assert store.stats()["applied"] == 1
