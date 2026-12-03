#!/usr/bin/env bash
# Encrypted off-host backup of the review database. Run on the Docker host, daily.
#
#   1. Online SQLite backup inside the container (review-db backup, integrity-checked).
#   2. Copy it to a local staging dir, then remove the in-volume copy.
#   3. Encrypt with age to BACKUP_AGE_RECIPIENT and delete the plaintext.
#   4. Upload the .age file and its SHA-256 with BACKUP_OFFHOST_COMMAND.
#   5. Only after a successful upload, write the marker that the
#      ReviewOffhostBackupMissing alert reads (REVIEW_BACKUP_MARKER_FILE).
#
# Required environment:
#   BACKUP_AGE_RECIPIENT    age public key (age1...) of the backup recovery key
#   BACKUP_OFFHOST_COMMAND  upload command; {file} and {name} are replaced, e.g.
#                           'rclone copyto {file} offsite:review-backups/{name}'
# Optional:
#   COMPOSE                 compose command (default: docker compose -f docker-compose.yml)
#   BACKUP_STAGING_DIR      local staging directory (default: ./backup-staging)
#
# Usage: scripts/backup_offhost.sh [--dry-run]
# Example cron (03:15 UTC daily):
#   15 3 * * * cd /opt/review && BACKUP_AGE_RECIPIENT=age1... BACKUP_OFFHOST_COMMAND='rclone copyto {file} offsite:review/{name}' scripts/backup_offhost.sh >> /var/log/review-backup.log 2>&1
set -euo pipefail
umask 077

DRY_RUN=0
if [[ "${1:-}" == "--dry-run" ]]; then
  DRY_RUN=1
elif [[ $# -gt 0 ]]; then
  echo "usage: $0 [--dry-run]" >&2
  exit 2
fi

: "${BACKUP_AGE_RECIPIENT:?Set BACKUP_AGE_RECIPIENT to the age public key of the backup recovery key}"
: "${BACKUP_OFFHOST_COMMAND:?Set BACKUP_OFFHOST_COMMAND, e.g. rclone copyto {file} remote:path/{name}}"
[[ "$BACKUP_AGE_RECIPIENT" == age1* ]] || { echo "BACKUP_AGE_RECIPIENT must be an age public key (age1...)" >&2; exit 2; }
[[ "$BACKUP_OFFHOST_COMMAND" == *"{file}"* ]] || { echo "BACKUP_OFFHOST_COMMAND must contain {file}" >&2; exit 2; }

COMPOSE="${COMPOSE:-docker compose -f docker-compose.yml}"
STAGING="${BACKUP_STAGING_DIR:-./backup-staging}"
NAME="review-$(date -u +%Y%m%dT%H%M%SZ).db"
IN_CONTAINER="/data/backups/$NAME"
PLAIN="$STAGING/$NAME"
ENCRYPTED="$PLAIN.age"
MARKER_PY="import pathlib, time; p = pathlib.Path('/data/backups/last-offhost-backup'); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(str(int(time.time())))"
REMOVE_PY="import pathlib; pathlib.Path('$IN_CONTAINER').unlink(missing_ok=True)"

run() {
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '+ %s\n' "$*"
  else
    "$@"
  fi
}

cleanup() {
  if [[ $DRY_RUN -eq 0 && -f "$PLAIN" ]]; then rm -f -- "$PLAIN"; fi
}
trap cleanup EXIT

upload() {
  local file="$1" name
  name="$(basename -- "$file")"
  local command="${BACKUP_OFFHOST_COMMAND//\{file\}/$file}"
  command="${command//\{name\}/$name}"
  run bash -c "$command"
}

if [[ $DRY_RUN -eq 0 ]]; then
  command -v age >/dev/null || { echo "age is not installed (https://age-encryption.org)" >&2; exit 1; }
  mkdir -p -- "$STAGING"
fi

# shellcheck disable=SC2086  # COMPOSE is intentionally word-split
run $COMPOSE exec -T web review-db backup --database /data/review.db --file "$IN_CONTAINER"
# shellcheck disable=SC2086
run $COMPOSE cp "web:$IN_CONTAINER" "$PLAIN"
# shellcheck disable=SC2086
run $COMPOSE exec -T web python -c "$REMOVE_PY"

if [[ $DRY_RUN -eq 1 ]]; then
  printf '+ sha256sum %s > %s.sha256\n' "$PLAIN" "$ENCRYPTED"
else
  (cd -- "$STAGING" && sha256sum -- "$NAME") > "$ENCRYPTED.sha256"
fi
run age --encrypt --recipient "$BACKUP_AGE_RECIPIENT" --output "$ENCRYPTED" "$PLAIN"
run rm -f -- "$PLAIN"

upload "$ENCRYPTED"
upload "$ENCRYPTED.sha256"

# shellcheck disable=SC2086
run $COMPOSE exec -T web python -c "$MARKER_PY"
echo "Off-host backup complete: $NAME.age"
