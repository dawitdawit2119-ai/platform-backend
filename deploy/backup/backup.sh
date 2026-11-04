#!/bin/sh
# Nightly PostgreSQL backup: pg_dump (custom format) into /backups at BACKUP_TIME (local time),
# deleting dumps older than BACKUP_RETENTION_DAYS. Copy /backups off the server as well
# (see docs/self-hosting.md): a backup on the same disk doesn't survive a disk failure.
set -eu

BACKUP_TIME="${BACKUP_TIME:-02:30}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"

backup() {
    stamp=$(date +%Y%m%d-%H%M%S)
    file="/backups/${PGDATABASE}-${stamp}.dump"
    echo "$(date -Iseconds) backup: starting ${file}"
    if pg_dump --format=custom --no-owner --file="${file}.partial"; then
        mv "${file}.partial" "${file}"
        echo "$(date -Iseconds) backup: done ($(du -h "${file}" | cut -f1))"
    else
        rm -f "${file}.partial"
        echo "$(date -Iseconds) backup: FAILED" >&2
    fi
    find /backups -name "${PGDATABASE}-*.dump" -mtime "+${BACKUP_RETENTION_DAYS}" -print -delete
}

if [ "${1:-}" = "now" ]; then
    backup
    exit 0
fi

while :; do
    now=$(date +%s)
    next=$(date -d "$(date +%Y-%m-%d) ${BACKUP_TIME}" +%s)
    if [ "${next}" -le "${now}" ]; then
        next=$(date -d "$(date -d tomorrow +%Y-%m-%d) ${BACKUP_TIME}" +%s)
    fi
    sleep $((next - now))
    backup
done
