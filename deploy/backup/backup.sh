#!/bin/sh
# Nightly backup at BACKUP_TIME (local time): pg_dump (custom format) into /backups, plus an
# archive of uploaded files when the storage volume is mounted at /storage-data. Dumps older than
# BACKUP_RETENTION_DAYS and file archives older than FILES_BACKUP_RETENTION_DAYS are deleted. Copy /backups off the server as well
# (see docs/self-hosting.md): a backup on the same disk doesn't survive a disk failure.
set -eu

BACKUP_TIME="${BACKUP_TIME:-02:30}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
FILES_BACKUP_RETENTION_DAYS="${FILES_BACKUP_RETENTION_DAYS:-7}"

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

    if [ -d /storage-data ]; then
        archive="/backups/files-${stamp}.tar.gz"
        echo "$(date -Iseconds) backup: archiving uploaded files to ${archive}"
        if tar -czf "${archive}.partial" -C /storage-data .; then
            mv "${archive}.partial" "${archive}"
            echo "$(date -Iseconds) backup: files done ($(du -h "${archive}" | cut -f1))"
        else
            rm -f "${archive}.partial"
            echo "$(date -Iseconds) backup: files FAILED" >&2
        fi
        find /backups -name "files-*.tar.gz" -mtime "+${FILES_BACKUP_RETENTION_DAYS}" -print -delete
    fi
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
