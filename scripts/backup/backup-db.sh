#!/bin/sh
# Back up the Supabase database to Google Drive (docs/10 "Backups").
#
# Runs inside the backup image, started nightly by cron on the VPS:
#   docker compose --profile tools run --rm backup
#
# 1. pg_dump the database (custom format; includes the auth schema, so logins survive).
# 2. Encrypt it with age to BACKUP_AGE_RECIPIENT (a PUBLIC key). The private key is kept
#    in the team password manager, never on the server, so a stolen server or Drive
#    folder cannot read old backups.
# 3. Upload to BACKUP_RCLONE_REMOTE and delete copies older than BACKUP_KEEP_DAYS.
# 4. On any failure, email OPS_ALERT_EMAIL through ZeptoMail.
#
# Prints no secrets: never add `set -x` here.
set -eu

: "${BACKUP_KEEP_DAYS:=14}"
STAMP=$(date -u +%Y-%m-%dT%H%MZ)
NAME="dhrona-seo-$STAMP.dump.age"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

alert() {
    echo "backup FAILED: $1" >&2
    if [ -n "${OPS_ALERT_EMAIL:-}" ] && [ -n "${ZEPTOMAIL_TOKEN:-}" ]; then
        token=$ZEPTOMAIL_TOKEN
        case "$token" in
            [Zz]oho-enczapikey*) ;;
            *) token="Zoho-enczapikey $token" ;;
        esac
        body=$(printf '{"from":{"address":"%s","name":"%s"},"to":[{"email_address":{"address":"%s"}}],"subject":"Database backup failed","textbody":"The nightly database backup failed at %s: %s. Check /var/log/dhrona-backup.log on the server."}' \
            "${EMAIL_FROM_ADDRESS:-}" "${EMAIL_FROM_NAME:-Dhrona SEO}" "$OPS_ALERT_EMAIL" "$STAMP" "$1")
        curl -sS -o /dev/null --max-time 20 -X POST "${ZEPTOMAIL_API_URL:-https://api.zeptomail.com/v1.1/email}" \
            -H "Authorization: $token" -H "Content-Type: application/json" \
            --data "$body" || echo "the alert email could not be sent either" >&2
    fi
    exit 1
}

[ -n "${DATABASE_URL_DIRECT:-}" ] || alert "DATABASE_URL_DIRECT is not set"
[ -n "${BACKUP_AGE_RECIPIENT:-}" ] || alert "BACKUP_AGE_RECIPIENT is not set"
[ -n "${BACKUP_RCLONE_REMOTE:-}" ] || alert "BACKUP_RCLONE_REMOTE is not set"
[ -f "${RCLONE_CONFIG:-/nonexistent}" ] || alert "rclone is not configured (infra/rclone/rclone.conf missing)"

echo "$STAMP backup started"
pg_dump --format=custom --no-owner --no-privileges --schema=public --schema=auth \
    --file="$WORK/db.dump" "$DATABASE_URL_DIRECT" 2>"$WORK/pg_dump.err" \
    || alert "pg_dump: $(head -c 300 "$WORK/pg_dump.err" | tr -cd '[:alnum:] .,:;_/()=-')"
[ -s "$WORK/db.dump" ] || alert "pg_dump wrote an empty file"

age -r "$BACKUP_AGE_RECIPIENT" -o "$WORK/$NAME" "$WORK/db.dump" || alert "encryption failed"
rm -f "$WORK/db.dump"

rclone copyto --quiet "$WORK/$NAME" "$BACKUP_RCLONE_REMOTE/$NAME" || alert "upload to Google Drive failed"
rclone delete --quiet --min-age "${BACKUP_KEEP_DAYS}d" --include "dhrona-seo-*.dump.age" \
    "$BACKUP_RCLONE_REMOTE" || alert "deleting old backups failed"

SIZE=$(wc -c <"$WORK/$NAME" | tr -d ' ')
echo "$STAMP backup done: $NAME ($SIZE bytes)"
