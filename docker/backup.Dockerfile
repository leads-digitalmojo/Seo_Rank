# Nightly database backup: pg_dump, encrypt with age, upload to Google Drive with rclone.
# pg_dump must be at least the server's major version (Supabase runs Postgres 17).
FROM postgres:17-alpine
RUN apk add --no-cache rclone age curl
COPY scripts/backup/backup-db.sh /usr/local/bin/backup-db
ENTRYPOINT ["/usr/local/bin/backup-db"]
