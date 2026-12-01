#!/usr/bin/env bash
set -euo pipefail
umask 077

CONTAINER="${CONTAINER:-tg_parser_email_outreach}"
BATCH="${1:-}"
if [[ -z "$BATCH" ]]; then
    echo "Usage: $0 {all|canary_floodgate|balanced_floodgate|adaptive_control|conservative_floodgate}" >&2
    echo "Dry-run by default; set EXECUTE=1 to start the selected configuration(s)." >&2
    exit 2
fi
args=(
    python scripts/run_telegram_session_batches.py
    --batch "$BATCH"
    --pool /app/sessions/telegram_outreach_pool
    --store /app/var/lib/telegram-contact-pipeline/pipeline.sqlite3
    --log-dir /app/var/lib/telegram-contact-pipeline/batch-logs
)
if [[ "${EXECUTE:-0}" == "1" ]]; then
    args+=(--execute)
fi
if [[ "${CONTINUOUS:-0}" == "1" ]]; then
    args+=(--continuous)
fi
docker exec "$CONTAINER" "${args[@]}"
