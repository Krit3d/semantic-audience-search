import json
from pathlib import Path

import pytest

from scripts.run_telegram_session_batches import _selected, build_batches


def test_all_twelve_sessions_have_distinct_named_runnable_batches() -> None:
    sessions = [Path(f"{index:02d}.session") for index in range(12)]
    batches = build_batches(sessions)
    members = [name for batch in batches for name in batch["sessions"]]

    assert [batch["name"] for batch in batches] == [
        "canary_floodgate", "balanced_floodgate", "adaptive_control", "conservative_floodgate",
        "expansion20_floodgate",
    ]
    assert len(members) == len(set(members)) == 12
    assert [len(batch["sessions"]) for batch in batches] == [2, 5, 3, 2, 0]
    assert "--floodgate" in batches[2]["worker_args"]
    for index in (0, 1, 3):
        assert "--floodgate" in batches[index]["worker_args"]


def test_all_selects_four_batches_and_twelve_sessions() -> None:
    batches = build_batches([Path(f"{index:02d}.session") for index in range(12)])
    selected = _selected(batches, "all")
    assert len(selected) == 5
    assert sum(len(batch["sessions"]) for batch in selected) == 12


def test_new_sessions_join_balanced_without_reassigning_existing() -> None:
    previous = [
        {"name": "canary_floodgate", "sessions": ["02.session", "03.session"]},
        {"name": "balanced_floodgate", "sessions": ["04.session", "05.session", "06.session"]},
        {"name": "adaptive_control", "sessions": ["07.session", "08.session", "09.session"]},
        {"name": "conservative_floodgate", "sessions": ["10.session", "11.session"]},
    ]
    files = [Path(f"{index:02d}.session") for index in range(12)]
    batches = build_batches(files, previous)
    assert batches[0]["sessions"] == ["02.session", "03.session"]
    assert batches[1]["sessions"] == [
        "04.session", "05.session", "06.session", "00.session", "01.session",
    ]
    assert batches[2]["sessions"] == ["07.session", "08.session", "09.session"]
    assert batches[3]["sessions"] == ["10.session", "11.session"]


def test_single_batch_selection_still_works() -> None:
    batches = build_batches([Path(f"{index:02d}.session") for index in range(12)])
    selected = _selected(batches, "conservative_floodgate")
    assert len(selected) == 1
    assert selected[0]["name"] == "conservative_floodgate"


def test_refuses_partial_or_oversized_pool() -> None:
    with pytest.raises(ValueError, match="between 12 and 30"):
        build_batches([Path("only.session")])
    with pytest.raises(ValueError, match="between 12 and 30"):
        build_batches([Path(f"{index:02d}.session") for index in range(31)])


def test_expands_existing_twelve_to_thirty_without_reassignment() -> None:
    previous = [
        {"name": "canary_floodgate", "sessions": ["00.session", "01.session"]},
        {"name": "balanced_floodgate", "sessions": [f"{i:02d}.session" for i in range(2, 7)]},
        {"name": "adaptive_control", "sessions": [f"{i:02d}.session" for i in range(7, 10)]},
        {"name": "conservative_floodgate", "sessions": ["10.session", "11.session"]},
    ]
    batches = build_batches([Path(f"{i:02d}.session") for i in range(30)], previous)
    expansion = batches[-1]

    assert expansion["name"] == "expansion20_floodgate"
    assert expansion["sessions"] == [f"{i:02d}.session" for i in range(12, 30)]
    assert expansion["worker_args"][
        expansion["worker_args"].index("--adaptive-resolve-hourly-limit") + 1
    ] == "20"
    for batch in batches[:-1]:
        original = next(item for item in previous if item["name"] == batch["name"])
        assert batch["sessions"] == original["sessions"]


def test_active_selects_all_twelve_for_boundary_test() -> None:
    from scripts.run_telegram_session_batches import _execution_args

    batches = build_batches([Path(f"{index:02d}.session") for index in range(12)])
    selected = _selected(batches, "active")
    assert len(selected) == 5
    assert sum(len(batch["sessions"]) for batch in selected) == 12
    continuous = _execution_args(selected[0], True)
    assert "--once" not in continuous
    assert "--limit" not in continuous


def test_private_session_overrides_do_not_require_phone_numbers_in_source() -> None:
    from scripts.run_telegram_session_batches import _execution_args

    batches = build_batches([Path(f"{index:02d}.session") for index in range(12)])
    overrides = {
        "canary.session": {"--adaptive-resolve-daily-limit": "240"},
        "healthy.session": {
            "--adaptive-resolve-hourly-limit": "20",
            "--adaptive-resolve-daily-limit": "200",
        },
    }
    canary = _execution_args(batches[0], True, "/pool/canary.session", overrides)
    healthy = _execution_args(batches[1], True, "/pool/healthy.session", overrides)
    recovery = _execution_args(batches[1], True, "/pool/recovery.session", overrides)

    assert canary[canary.index("--adaptive-resolve-daily-limit") + 1] == "240"
    assert healthy[healthy.index("--adaptive-resolve-hourly-limit") + 1] == "20"
    assert healthy[healthy.index("--adaptive-resolve-daily-limit") + 1] == "200"
    assert recovery[recovery.index("--adaptive-resolve-hourly-limit") + 1] == "10"
    assert recovery[recovery.index("--adaptive-resolve-daily-limit") + 1] == "100"


def test_daily_220_rollout_preserves_exception_and_healthy_balanced_profile() -> None:
    from scripts.run_telegram_session_batches import _execution_args

    overrides = json.loads(
        (Path(__file__).resolve().parents[1] / "sessions" / "telegram_outreach_pool" / "session-overrides.json").read_text()
    )
    batches = build_batches([Path(f"{index:02d}.session") for index in range(12)])
    for name, settings in overrides.items():
        args = _execution_args(batches[0], True, f"/pool/{name}", overrides)
        expected = "200" if name == "+447509783460.session" else "220"
        assert args[args.index("--adaptive-resolve-daily-limit") + 1] == expected
    for name in ("+79114795225.session", "+79311110378.session"):
        args = _execution_args(batches[1], True, f"/pool/{name}", overrides)
        assert args[args.index("--adaptive-resolve-hourly-limit") + 1] == "20"
        assert args[args.index("--adaptive-resolve-daily-limit") + 1] == "220"
