#!/usr/bin/env bash
# Restore drill: prove the newest backup on Google Drive can be read back (docs/10).
#
#   make backup-drill KEY=/path/to/age-private-key.txt
#
# Run on a team member's machine, never on the server (the private key must not be
# there). Needs: rclone set up with the same Drive remote, age, PostgreSQL 17 client
# tools (brew install rclone age postgresql@17) and a local Postgres server.
# Restores into a throwaway local database, prints row counts next to the live
# database's, then drops the copy (DRILL_KEEP=1 keeps it). Prints counts only.
set -euo pipefail

KEY=${1:?usage: scripts/backup/restore-drill.sh <age private key file>}
REMOTE=${BACKUP_RCLONE_REMOTE:-gdrive:dhrona-seo-backups}
LOCAL_URL=${DRILL_DATABASE_URL:-postgresql://localhost:5432/postgres}
DB=dhrona_restore_drill
DRILL_URL="${LOCAL_URL%/*}/$DB"
TABLES="auth.users public.profiles public.organizations public.projects public.usage_events public.audits"

for brew_bin in /opt/homebrew/opt/postgresql@17/bin /usr/local/opt/postgresql@17/bin; do
    [ -d "$brew_bin" ] && PATH="$brew_bin:$PATH"
done
for tool in rclone age pg_restore psql; do
    command -v "$tool" >/dev/null || { echo "missing $tool (brew install rclone age postgresql@17)"; exit 1; }
done
major=$(pg_restore --version | grep -oE '[0-9]+' | head -1)
[ "$major" -ge 17 ] || { echo "pg_restore $major is too old for the Postgres 17 dump: brew install postgresql@17"; exit 1; }
case "$LOCAL_URL" in
    *@localhost[:/]* | *@127.0.0.1[:/]* | postgresql://localhost[:/]* | postgresql://127.0.0.1[:/]*) ;;
    *) echo "DRILL_DATABASE_URL must be a local server"; exit 1 ;;
esac
[ -r "$KEY" ] || { echo "cannot read the key file"; exit 1; }

WORK=$(mktemp -d)
cleanup() {
    rm -rf "$WORK"
    if [ -z "${DRILL_KEEP:-}" ]; then
        psql "$LOCAL_URL" -qc "DROP DATABASE IF EXISTS $DB" >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT

latest=$(rclone lsf "$REMOTE" --include 'dhrona-seo-*.dump.age' | sort | tail -1)
[ -n "$latest" ] || { echo "FAIL no backups found in $REMOTE"; exit 1; }
echo "Newest backup: $latest"
rclone copyto "$REMOTE/$latest" "$WORK/backup.age"
age -d -i "$KEY" -o "$WORK/db.dump" "$WORK/backup.age"

psql "$LOCAL_URL" -qc "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB"
# Supabase roles named in grants and policies; creating them avoids restore errors.
for role in anon authenticated service_role; do
    psql "$LOCAL_URL" -tAc "SELECT 1 FROM pg_roles WHERE rolname = '$role'" | grep -q 1 \
        || psql "$LOCAL_URL" -qc "CREATE ROLE $role NOLOGIN"
done
pg_restore --no-owner --no-privileges --dbname "$DRILL_URL" "$WORK/db.dump" 2>"$WORK/restore.log" || true
errors=$(grep -c "error:" "$WORK/restore.log" || true)
echo "Restore finished with $errors error(s) (Supabase-only extensions and roles cause a few)."

printf '%-24s %10s %10s\n' table backup live
ok=1
for table in $TABLES; do
    restored=$(psql "$DRILL_URL" -tAc "SELECT count(*) FROM $table" 2>/dev/null || echo missing)
    live=$(psql "${DATABASE_URL_DIRECT:-}" -tAc "SELECT count(*) FROM $table" 2>/dev/null || echo "?")
    printf '%-24s %10s %10s\n' "$table" "$restored" "$live"
    [ "$restored" != "missing" ] || ok=0
done
users=$(psql "$DRILL_URL" -tAc "SELECT count(*) FROM auth.users" 2>/dev/null || echo 0)
orgs=$(psql "$DRILL_URL" -tAc "SELECT count(*) FROM public.organizations" 2>/dev/null || echo 0)
if [ "$ok" = 1 ] && [ "$users" -gt 0 ] && [ "$orgs" -gt 0 ]; then
    echo "PASS the backup restores: logins and organizations are there."
    echo "(Live counts can be higher: they include changes since the backup.)"
else
    echo "FAIL the backup is missing tables or rows"
    exit 1
fi
