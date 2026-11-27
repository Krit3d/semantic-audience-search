#!/usr/bin/env bash
set -u

ROOT=/opt/telethon-scraper
OUT="$ROOT/var/lib/telegram-full-discovery-20261125"
POOL="$ROOT/sessions/telegram_outreach_pool"
CONTAINER=tg_parser_email_outreach
mkdir -p "$OUT/logs"

sessions=("$POOL"/*.session)
if [[ ${#sessions[@]} -ne 10 ]]; then
    echo "Expected exactly 10 sessions, found ${#sessions[@]}" >&2
    exit 1
fi

pids=()
for shard in "${!sessions[@]}"; do
    name=$(basename "${sessions[$shard]}")
    number=$((shard + 1))
    docker exec "$CONTAINER" python scripts/discover_telegram_personal_contacts.py \
        --session "/app/sessions/telegram_outreach_pool/$name" \
        --shard-count 10 \
        --shard-index "$shard" \
        --output "/app/var/lib/telegram-full-discovery-20261125/shard-$number.csv" \
        --coverage-output "/app/var/lib/telegram-full-discovery-20261125/shard-$number.coverage.csv" \
        > "$OUT/logs/shard-$number.log" 2>&1 &
    pids+=("$!")
done

status=0
for pid in "${pids[@]}"; do
    wait "$pid" || status=1
done

printf 'FULL_DISCOVERY_STATUS=%s SHARDS=%s\n' "$status" "${#sessions[@]}"
exit "$status"
