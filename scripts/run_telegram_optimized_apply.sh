#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT=/opt/telethon-scraper
OUT="$ROOT/var/lib/telegram-contact-pipeline"
BACKUPS="$ROOT/var/backups/telegram-contact-pipeline"
CONTAINER=tg_parser_email_outreach
APPLY_INTERVAL_SECONDS="${APPLY_INTERVAL_SECONDS:-300}"

if [[ "${TELEGRAM_APPLY_CONFIRM:-}" != "APPLY_VERIFIED_ONLY" ]]; then
    echo "Refusing DB writes. Set TELEGRAM_APPLY_CONFIRM=APPLY_VERIFIED_ONLY after a successful dry-run." >&2
    exit 1
fi

mkdir -p "$OUT/apply-logs" "$BACKUPS"
chmod 700 "$ROOT/var" "$ROOT/var/lib" "$ROOT/var/backups" "$OUT" "$OUT/apply-logs" "$BACKUPS"
while true; do
    stamp=$(date -u +%Y%m%dT%H%M%S)
    docker exec "$CONTAINER" python scripts/apply_telegram_contact_pipeline.py \
        --store /app/var/lib/telegram-contact-pipeline/pipeline.sqlite3 \
        --batch-size 100 \
        --backup-dir /app/var/backups/telegram-contact-pipeline \
        --report "/app/var/lib/telegram-contact-pipeline/apply-logs/apply-$stamp.json" \
        --apply
    sleep "$APPLY_INTERVAL_SECONDS"
done
