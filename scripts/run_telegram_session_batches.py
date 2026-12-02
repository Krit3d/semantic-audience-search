"""Run named session batches independently or all four explicit test configurations."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_BOUNDARY20_ARGS = (
    "--adaptive-min-interval", "60", "--adaptive-total-hourly-limit", "30",
    "--adaptive-total-daily-limit", "400", "--adaptive-resolve-hourly-limit", "20",
    "--adaptive-resolve-daily-limit", "200", "--pool-resolve-hourly-limit", "60",
    "--floodgate-resolve-max-calls", "10", "--floodgate-resolve-hourly-limit", "20",
)

_BATCH_SPECS = (
    ("canary_floodgate", 2, _BOUNDARY20_ARGS),
    ("balanced_floodgate", 5, (
        "--adaptive-min-interval", "120", "--adaptive-total-hourly-limit", "20",
        "--adaptive-total-daily-limit", "300", "--adaptive-resolve-hourly-limit", "10",
        "--adaptive-resolve-daily-limit", "100", "--pool-resolve-hourly-limit", "20",
        "--floodgate-resolve-max-calls", "5", "--floodgate-resolve-hourly-limit", "10",
    )),
    ("adaptive_control", 3, _BOUNDARY20_ARGS),
    ("conservative_floodgate", 2, _BOUNDARY20_ARGS),
    ("expansion20_floodgate", 18, _BOUNDARY20_ARGS),
)


def _load_session_overrides(pool: Path) -> dict[str, dict[str, str]]:
    """Load private per-session limits without storing phone-based names in Git."""
    try:
        payload = json.loads(
            (pool / "session-overrides.json").read_text(encoding="utf-8")
        )
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}
    if not isinstance(payload, dict):
        raise ValueError("Session overrides must be a JSON object")
    return payload


def build_batches(
    session_files: list[Path], previous_batches: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    capacity = sum(spec[1] for spec in _BATCH_SPECS)
    minimum = sum(spec[1] for spec in _BATCH_SPECS if spec[0] != "expansion20_floodgate")
    files = sorted(session_files, key=lambda path: path.name)
    if not minimum <= len(files) <= capacity:
        raise ValueError(f"Expected between {minimum} and {capacity} sessions, found {len(files)}")
    by_name = {path.name: path for path in files}
    previous = {
        str(batch["name"]): [str(name) for name in batch.get("sessions", [])]
        for batch in previous_batches or []
    }
    members: dict[str, list[Path]] = {}
    used: set[str] = set()
    for name, size, _extra_args in _BATCH_SPECS:
        retained = [by_name[item] for item in previous.get(name, []) if item in by_name]
        if len(retained) > size:
            raise ValueError(f"Previous batch {name} exceeds its configured size")
        members[name] = retained
        used.update(path.name for path in retained)
    unassigned = [path for path in files if path.name not in used]
    for name, size, _extra_args in _BATCH_SPECS:
        available = size - len(members[name])
        members[name].extend(unassigned[:available])
        del unassigned[:available]
    if unassigned:
        raise ValueError("Session assignments are incomplete")

    batches = []
    for name, _size, extra_args in _BATCH_SPECS:
        args = [
            "--adaptive-safety", "--once", "--limit", "1", "--floodgate",
            *extra_args,
        ]
        batches.append({
            "name": name,
            "sessions": [path.name for path in members[name]],
            "session_paths": [str(path) for path in members[name]],
            "worker_args": args,
        })
    return batches


def _selected(batches: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    if name in {"all", "active"}:
        return batches
    batch = next((item for item in batches if item["name"] == name), None)
    if batch is None:
        raise ValueError(f"Unknown batch: {name}")
    return [batch]


def _execution_args(
    batch: dict[str, Any], continuous: bool, session_path: str | None = None,
    session_overrides: dict[str, dict[str, str]] | None = None,
) -> list[str]:
    args = list(batch["worker_args"])
    if continuous:
        args = [item for item in args if item not in {"--once", "--limit", "1"}]
    overrides = (session_overrides or {}).get(Path(session_path).name, {}) if session_path else {}
    for flag, value in overrides.items():
        if flag in args:
            args[args.index(flag) + 1] = value
        else:
            args.extend([flag, value])
    return args


async def _run_one(
    python: str, store: Path, pool_store: Path, log_dir: Path,
    session_path: str, worker_args: list[str],
) -> int:
    name = Path(session_path).name
    command = [
        python, str(PROJECT_ROOT / "scripts" / "run_telegram_contact_worker.py"),
        "--session", session_path, "--store", str(store),
        "--pool-safety-store", str(pool_store), *worker_args,
    ]
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / f"{name}.log").open("a", encoding="utf-8") as log:
        process = await asyncio.create_subprocess_exec(*command, stdout=log, stderr=log)
        return await process.wait()


async def run(args: argparse.Namespace) -> int:
    pool = Path(args.pool).expanduser().resolve()
    manifest = pool / "batches.json"
    try:
        previous_batches = json.loads(manifest.read_text(encoding="utf-8")).get("batches", [])
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        previous_batches = []
    batches = build_batches(list(pool.glob("*.session")), previous_batches)
    session_overrides = _load_session_overrides(pool)
    manifest.write_text(json.dumps({"batches": batches}, ensure_ascii=False, indent=2), encoding="utf-8")
    selected = _selected(batches, args.batch)
    print(json.dumps({"batches": [
        {
            "name": batch["name"], "sessions": batch["sessions"],
            "worker_args": _execution_args(batch, args.continuous),
        }
        for batch in selected
    ]}, ensure_ascii=False, indent=2))
    if not args.execute:
        print("Dry run only. Add --execute to start the selected batch configuration(s).")
        return 0
    store = Path(args.store).expanduser().resolve()
    if not store.is_file():
        raise FileNotFoundError(f"Pipeline store is missing: {store}")
    log_root = Path(args.log_dir).expanduser().resolve()
    results = await asyncio.gather(*(
        _run_one(
            args.python, store, store.with_name(f"pool-safety-{batch['name']}.sqlite3"),
            log_root / batch["name"], session_path,
            _execution_args(batch, args.continuous, session_path, session_overrides),
        )
        for batch in selected
        for session_path in batch["session_paths"]
    ))
    return 1 if any(results) else 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True, choices=["active", "all", *(spec[0] for spec in _BATCH_SPECS)])
    parser.add_argument("--pool", default=str(PROJECT_ROOT / "sessions" / "telegram_outreach_pool"))
    parser.add_argument("--store", default=str(PROJECT_ROOT / "var" / "lib" / "telegram-contact-pipeline" / "pipeline.sqlite3"))
    parser.add_argument("--log-dir", default=str(PROJECT_ROOT / "var" / "lib" / "telegram-contact-pipeline" / "batch-logs"))
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--execute", action="store_true", help="Actually start the selected configuration(s); default is dry-run")
    parser.add_argument("--continuous", action="store_true", help="Keep processing instead of one author per session")
    return parser.parse_args()


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(asyncio.run(run(parse_args())))
