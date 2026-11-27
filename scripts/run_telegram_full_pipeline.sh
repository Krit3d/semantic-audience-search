#!/usr/bin/env bash
set -euo pipefail

ROOT=/opt/telethon-scraper
OUT="$ROOT/var/lib/telegram-full-discovery-20261125"
DISCOVERY_PID=$(<"$OUT/manager.pid")

echo "PIPELINE_STAGE=WAIT_DISCOVERY"
while kill -0 "$DISCOVERY_PID" 2>/dev/null; do
    sleep 30
done

discovery_result=$(tail -n 1 "$OUT/manager.log")
if [[ "$discovery_result" != *"FULL_DISCOVERY_STATUS=0"* ]]; then
    echo "PIPELINE_STOPPED=DISCOVERY_INCOMPLETE $discovery_result"
    exit 1
fi

echo "PIPELINE_STAGE=TWO_SESSION_VALIDATION"
cd "$ROOT"
scripts/run_telegram_full_validation.sh

echo "PIPELINE_STAGE=METADATA_BACKUP"
docker exec tg_parser_email_outreach python scripts/backup_telegram_contact_metadata.py \
    --input '/app/var/lib/telegram-full-discovery-20261125/validation-*.csv' \
    --output /app/var/lib/telegram-full-discovery-20261125/metadata-backup.jsonl.gz

echo "PIPELINE_STAGE=ATOMIC_APPLY"
docker exec tg_parser_email_outreach python scripts/apply_telegram_verified_contacts.py \
    --input '/app/var/lib/telegram-full-discovery-20261125/validation-*.csv' \
    --backup-file /app/var/lib/telegram-full-discovery-20261125/metadata-backup.jsonl.gz \
    --apply \
    --report /app/var/lib/telegram-full-discovery-20261125/apply-report.json

echo "PIPELINE_STATUS=COMPLETE"
