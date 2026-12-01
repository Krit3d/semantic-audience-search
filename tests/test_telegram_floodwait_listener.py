import json
from pathlib import Path

from scripts.listen_telegram_floodwaits import FloodWaitListener


def _write_safety(pool: Path, session: str, count: int, *, seconds: int = 12) -> None:
    (pool / f"{session}.safety.json").write_text(json.dumps({
        "floodwait_count": count,
        "last_flood_wait_at": 1000,
        "last_flood_wait_s": seconds,
        "last_flood_wait_method": "resolve",
        "not_before": 1120,
    }), encoding="utf-8")


def _listener(tmp_path: Path, **kwargs) -> FloodWaitListener:
    return FloodWaitListener(
        tmp_path / "pool", tmp_path / "listener-state.json", tmp_path / "events.jsonl",
        clock=lambda: 1010, **kwargs,
    )


def test_only_new_increments_emit_and_survive_restart(tmp_path: Path) -> None:
    pool = tmp_path / "pool"
    pool.mkdir()
    _write_safety(pool, "one", 2)
    (pool / "batches.json").write_text(json.dumps({
        "batches": [{"name": "canary", "sessions": ["one.session"]}],
    }), encoding="utf-8")
    listener = _listener(tmp_path)

    assert listener.scan() == []
    _write_safety(pool, "one", 3, seconds=20)
    events = listener.scan()
    assert len(events) == 1
    assert events[0]["batch"] == "canary"
    assert events[0]["new_events"] == 1
    assert events[0]["flood_wait_s"] == 20
    assert events[0]["retry_after_s"] == 110
    assert listener.scan() == []

    restarted = _listener(tmp_path)
    assert restarted.scan() == []
    _write_safety(pool, "one", 5)
    assert restarted.scan()[0]["new_events"] == 2
    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2


def test_existing_history_is_silent_by_default_and_opt_in(tmp_path: Path) -> None:
    pool = tmp_path / "pool"
    pool.mkdir()
    _write_safety(pool, "one", 4)

    assert _listener(tmp_path).scan() == []
    historical = FloodWaitListener(
        pool, tmp_path / "other-state.json", tmp_path / "other-events.jsonl",
        include_existing=True, clock=lambda: 1010,
    ).scan()
    assert len(historical) == 1
    assert historical[0]["new_events"] == 4


def test_malformed_file_is_ignored_without_losing_previous_state(tmp_path: Path) -> None:
    pool = tmp_path / "pool"
    pool.mkdir()
    path = pool / "one.safety.json"
    _write_safety(pool, "one", 1)
    listener = _listener(tmp_path)
    listener.scan()
    path.write_text("{broken", encoding="utf-8")

    assert listener.scan() == []
    _write_safety(pool, "one", 2)
    assert len(listener.scan()) == 1
