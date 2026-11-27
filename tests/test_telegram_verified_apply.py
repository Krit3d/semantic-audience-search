import importlib.util
from pathlib import Path


def _module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "apply_telegram_verified_contacts.py"
    spec = importlib.util.spec_from_file_location("telegram_verified_apply", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _candidate(statuses: list[str]):
    evidence = [{"source_type": "channel_about", "score": 90, "role": "personal"}]
    return {
        "username": "verified_user",
        "best_score": 90,
        "evidence": evidence,
        "checks": [
            {
                "profile_status": status,
                "resolved_with_session": f"session-{index}.session",
                "username": "verified_user",
                "reason": "ok" if status == "session_profile_verified" else "mismatch",
            }
            for index, status in enumerate(statuses)
        ],
    }


def test_two_matching_sessions_create_strict_contact() -> None:
    module = _module()
    contact, status, _ = module._verified_contact(
        "20", _candidate(["session_profile_verified", "session_profile_verified"]),
    )
    assert status == "profile_verified"
    assert contact["telegram_id"] == "20"
    assert contact["verification"]["session_count"] == 2
    assert contact["verification"]["message_probe_sent"] is False


def test_session_conflict_never_becomes_verified() -> None:
    module = _module()
    contact, status, reason = module._verified_contact(
        "20", _candidate(["session_profile_verified", "rejected"]),
    )
    assert contact is None
    assert status == "unverified"
    assert reason == "session_result_conflict"


def test_one_session_is_not_enough() -> None:
    module = _module()
    contact, status, _ = module._verified_contact("20", _candidate(["session_profile_verified"]))
    assert contact is None
    assert status == "unverified"
