#!/usr/bin/env bash
set -u

ROOT=/opt/telethon-scraper
OUT="$ROOT/var/lib/telegram-full-discovery-20261125"
POOL="$ROOT/sessions/telegram_outreach_pool"
CONTAINER=tg_parser_email_outreach
mkdir -p "$OUT/logs"
sessions=("$POOL"/*.session)

for pass in 1 2; do
    pids=()
    for shard in "${!sessions[@]}"; do
        number=$((shard + 1))
        session_index=$(( (shard + pass) % ${#sessions[@]} ))
        name=$(basename "${sessions[$session_index]}")
        docker exec "$CONTAINER" python scripts/validate_telegram_contacts.py \
            --session "/app/sessions/telegram_outreach_pool/$name" \
            --input "/app/var/lib/telegram-full-discovery-20261125/shard-$number.csv" \
            --output "/app/var/lib/telegram-full-discovery-20261125/validation-shard-$number-pass-$pass.csv" \
            > "$OUT/logs/validation-shard-$number-pass-$pass.log" 2>&1 &
        pids+=("$!")
    done
    status=0
    for pid in "${pids[@]}"; do
        wait "$pid" || status=1
    done
    if [[ "$status" -ne 0 ]]; then
        echo "FULL_VALIDATION_STATUS=1 PASS=$pass"
        exit 1
    fi
    echo "FULL_VALIDATION_PASS_COMPLETE=$pass"
done

echo "FULL_VALIDATION_STATUS=0"
