#!/usr/bin/env bash
set -Eeuo pipefail

SOURCE="/opt/telethon-scraper/backups"
DEST="conf:db-backups/germany/postgresql"
LOG="/var/log/db-backup-upload.log"

exec >>"$LOG" 2>&1

echo
echo "===== $(date --iso-8601=seconds): upload started ====="

rclone move "$SOURCE" "$DEST" \
  --include "/backup_*.sql.gz" \
  --min-age 30m \
  --checksum \
  --transfers 2 \
  --checkers 4 \
  --retries 5 \
  --low-level-retries 10 \
  --bwlimit 20M \
  --stats 1m \
  --log-level INFO

echo "===== $(date --iso-8601=seconds): upload finished successfully ====="
