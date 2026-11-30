#!/usr/bin/env bash
set -u
umask 077

ROOT=/opt/telethon-scraper
OUT="$ROOT/var/lib/telegram-contact-pipeline"
STORE="$OUT/pipeline.sqlite3"
POOL="$ROOT/sessions/telegram_outreach_pool"
CONTAINER=tg_parser_email_outreach
CHUNK_DELAY_SECONDS="${CHUNK_DELAY_SECONDS:-120}"
CANARY_DELAY_SECONDS="${CANARY_DELAY_SECONDS:-300}"
ADAPTIVE_CANARY_WORKERS="${ADAPTIVE_CANARY_WORKERS:-0}"
ADAPTIVE_CANARY_SESSIONS="${ADAPTIVE_CANARY_SESSIONS:-}"
mkdir -p "$OUT/logs"

if [[ ! -f "$STORE" ]]; then
    echo "SQLite store is missing. Run initialize_telegram_contact_pipeline.py first." >&2
    exit 1
fi
sessions=("$POOL"/*.session)
if [[ ${#sessions[@]} -ne 10 ]]; then
    echo "Expected exactly 10 sessions, found ${#sessions[@]}" >&2
    exit 1
fi
if (( ADAPTIVE_CANARY_WORKERS < 0 || ADAPTIVE_CANARY_WORKERS > 10 )); then
    echo "ADAPTIVE_CANARY_WORKERS must be between 0 and 10." >&2
    exit 1
fi
if [[ -n "$ADAPTIVE_CANARY_SESSIONS" ]]; then
    IFS=',' read -ra requested_sessions <<< "$ADAPTIVE_CANARY_SESSIONS"
    for requested_name in "${requested_sessions[@]}"; do
        found=0
        for session_path in "${sessions[@]}"; do
            if [[ $(basename "$session_path") == "$requested_name" ]]; then
                found=1
                break
            fi
        done
        if [[ $found -ne 1 ]]; then
            echo "Unknown adaptive canary session: $requested_name" >&2
            exit 1
        fi
    done
fi

pids=()
ensure_workers_alive() {
    local pid
    for pid in "${pids[@]}"; do
        if ! kill -0 "$pid" 2>/dev/null; then
            wait "$pid" || true
            echo "Worker PID $pid exited during staged startup; refusing to start more sessions." >&2
            return 1
        fi
    done
}

for shard in "${!sessions[@]}"; do
    name=$(basename "${sessions[$shard]}")
    number=$((shard + 1))
    adaptive_args=()
    adaptive_enabled=0
    if [[ -n "$ADAPTIVE_CANARY_SESSIONS" ]]; then
        case ",$ADAPTIVE_CANARY_SESSIONS," in
            *",$name,"*) adaptive_enabled=1 ;;
        esac
    elif (( shard < ADAPTIVE_CANARY_WORKERS )); then
        adaptive_enabled=1
    fi
    if (( adaptive_enabled )); then
        adaptive_args=(
            --adaptive-safety
            --pool-safety-store /app/var/lib/telegram-contact-pipeline/pool-safety.sqlite3
        )
    fi
    docker exec "$CONTAINER" python scripts/run_telegram_contact_worker.py \
        --session "/app/sessions/telegram_outreach_pool/$name" \
        --store /app/var/lib/telegram-contact-pipeline/pipeline.sqlite3 \
        "${adaptive_args[@]}" \
        > "$OUT/logs/worker-$number.log" 2>&1 &
    pids+=("$!")
    if [[ $shard -eq 0 ]]; then
        sleep "$CANARY_DELAY_SECONDS"
        ensure_workers_alive || exit 1
    elif [[ $((shard % 3)) -eq 0 ]]; then
        sleep "$CHUNK_DELAY_SECONDS"
        ensure_workers_alive || exit 1
    fi
done

status=0
for pid in "${pids[@]}"; do
    wait "$pid" || status=1
done
printf 'OPTIMIZED_POOL_STATUS=%s WORKERS=%s\n' "$status" "${#sessions[@]}"
exit "$status"
