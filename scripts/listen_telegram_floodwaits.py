"""Listen for new Telegram FloodWait events from persistent session safety files."""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FloodWaitListener:
    """Detect counter increments without replaying historical events on restart."""

    def __init__(
        self,
        pool: str | Path,
        state_path: str | Path,
        events_path: str | Path,
        *,
        include_existing: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.pool = Path(pool)
        self.state_path = Path(state_path)
        self.events_path = Path(events_path)
        self.include_existing = include_existing
        self.clock = clock
        self._sessions = self._load_state()
        self._batches = self._load_batches()

    def _load_state(self) -> dict[str, dict[str, int]]:
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}
        sessions = payload.get("sessions", {})
        return sessions if isinstance(sessions, dict) else {}

    def _load_batches(self) -> dict[str, str]:
        try:
            payload = json.loads((self.pool / "batches.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}
        return {
            session: str(batch["name"])
            for batch in payload.get("batches", [])
            for session in batch.get("sessions", [])
        }

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps({"sessions": self._sessions}, sort_keys=True), encoding="utf-8",
        )
        temporary.replace(self.state_path)

    def scan(self) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for path in sorted(self.pool.glob("*.safety.json")):
            session = path.name.removesuffix(".safety.json")
            try:
                safety = json.loads(path.read_text(encoding="utf-8"))
                count = max(0, int(safety.get("floodwait_count", 0)))
                observed_at = int(float(safety.get("last_flood_wait_at", 0)))
            except (json.JSONDecodeError, OSError, TypeError, ValueError):
                continue
            previous = self._sessions.get(session)
            is_new = (
                previous is not None and count > int(previous.get("count", 0))
            ) or (
                previous is None and self.include_existing and count > 0
            )
            if is_new:
                previous_count = int(previous.get("count", 0)) if previous is not None else 0
                events.append({
                    "event": "floodwait",
                    "detected_at": datetime.fromtimestamp(
                        self.clock(), timezone.utc,
                    ).isoformat(),
                    "session": session,
                    "session_file": f"{session}.session",
                    "batch": self._batches.get(f"{session}.session", "unknown"),
                    "new_events": count - previous_count,
                    "total_events": count,
                    "flood_wait_s": int(safety.get("last_flood_wait_s", 0)),
                    "method": safety.get("last_flood_wait_method") or "unknown",
                    "observed_at": observed_at,
                    "retry_after_s": max(0, int(float(safety.get("not_before", 0)) - self.clock())),
                })
            self._sessions[session] = {"count": count, "observed_at": observed_at}
        self._save_state()
        if events:
            self.events_path.parent.mkdir(parents=True, exist_ok=True)
            with self.events_path.open("a", encoding="utf-8") as handle:
                for event in events:
                    handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        return events


def run(args: argparse.Namespace) -> int:
    listener = FloodWaitListener(
        args.pool, args.state, args.events, include_existing=args.include_existing,
    )
    while True:
        events = listener.scan()
        for event in events:
            print(json.dumps(event, ensure_ascii=False), flush=True)
        if args.once:
            print(json.dumps({"status": "scan_complete", "sessions": len(listener._sessions)}), flush=True)
            return 0
        if not getattr(run, "_started", False):
            print(json.dumps({"status": "listening", "sessions": len(listener._sessions)}), flush=True)
            setattr(run, "_started", True)
        time.sleep(args.interval)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool", default=str(PROJECT_ROOT / "sessions" / "telegram_outreach_pool"))
    parser.add_argument("--state", default=str(PROJECT_ROOT / "var" / "lib" / "telegram-contact-pipeline" / "floodwait-listener-state.json"))
    parser.add_argument("--events", default=str(PROJECT_ROOT / "var" / "lib" / "telegram-contact-pipeline" / "floodwait-events.jsonl"))
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--include-existing", action="store_true", help="Emit already recorded FloodWaits on first scan")
    return parser.parse_args()


if __name__ == "__main__":
    try:
        raise SystemExit(run(parse_args()))
    except KeyboardInterrupt:
        raise SystemExit(0)
