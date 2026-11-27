#!/usr/bin/env bash
set -euo pipefail

ROOT=/opt/telethon-scraper
OUT="$ROOT/var/lib/telegram-contact-pipeline"
LEGACY="$ROOT/var/lib/telegram-full-discovery-20261125"
CONTAINER=tg_parser_email_outreach
SNAPSHOT="$OUT/legacy-snapshot"
mkdir -p "$OUT" "$SNAPSHOT"
rm -f "$SNAPSHOT"/shard-*.csv
cp "$LEGACY"/shard-*.csv "$SNAPSHOT"/

extra=()
if [[ "${SKIP_DESCRIPTIONS:-0}" == "1" ]]; then
    extra+=(--skip-descriptions)
fi

docker exec "$CONTAINER" python scripts/initialize_telegram_contact_pipeline.py \
    --store /app/var/lib/telegram-contact-pipeline/pipeline.sqlite3 \
    --legacy-contacts '/app/var/lib/telegram-contact-pipeline/legacy-snapshot/shard-*.csv' \
    --legacy-coverage '/app/var/lib/telegram-contact-pipeline/legacy-snapshot/shard-*.coverage.csv' \
    "${extra[@]}"
