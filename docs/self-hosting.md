# Self-hosting the WeTruck backend

The backend runs on one Linux server with Docker Compose. No AWS account is needed.

## Quick start (3 commands)

On a fresh Ubuntu 24.04 server (2 vCPU / 4 GB is enough for a pilot):

```bash
git clone <repo> /opt/wetruck && cd /opt/wetruck
sudo ./wetruck install
./wetruck status
```

`install` asks for your domain (or nothing, for test mode on the server's IP), the admin e-mail and,
optionally, the SMTP account. It then installs Docker, generates every password and secret, gets the
HTTPS certificate, starts everything, schedules certificate renewal and prints the admin login.
Before running it with a domain, create two DNS A records pointing at the server: `api.<domain>` and
`files.<domain>`.

| Task | Command |
|---|---|
| What's running, health, disk, backups, job queue | `./wetruck status` |
| Follow logs | `./wetruck logs` or `./wetruck logs worker` |
| Deploy the latest code (backs up first, migrates) | `./wetruck update` |
| Backup now | `./wetruck backup` |
| Restore | `./wetruck restore backups/<db>-<time>.dump [backups/files-<time>.tar.gz]` |
| Test mode → real domain with HTTPS | `sudo ./wetruck ssl` |
| Change a setting | `./wetruck set KEY VALUE` then `./wetruck restart` |
| Database console | `./wetruck db` |

Test mode (no domain) serves the API on `http://<server-ip>` and files on port 8080, with no HTTPS. Use it
to check the server works; switch to a domain before real users sign in. Browser sign-in from the
frontends needs the HTTPS mode.

The rest of this page explains what the tool does, for when you need to do it by hand.

| Before (AWS) | Self-hosted | Setting |
|---|---|---|
| Lambda + Mangum | `api` container (uvicorn, several processes) behind nginx | — |
| S3 | SeaweedFS (S3-compatible, Apache-2.0) in the `storage` container | `STORAGE_BACKEND=selfhosted` |
| SQS + job Lambda | `job_queue` table in PostgreSQL + `worker` container | `QUEUE_BACKEND=postgres` |
| EventBridge schedules | `scheduler` container | `SCHEDULE_<JOB>` |
| Secrets Manager | `.env.production` on the server | `SECRETS_BACKEND=env` |
| RDS | `db` container (PostGIS 16) with a nightly `pg_dump` | — |

AWS still works: `STORAGE_BACKEND=s3`, `QUEUE_BACKEND=sqs`, `SECRETS_BACKEND=aws`. Inside Lambda these
are the defaults, so the existing AWS deployment keeps running unchanged. The one exception is tracing:
set `OTEL_EXPORTER_OTLP_ENDPOINT` there, because the hardcoded collector address was removed.

**Data location.** Ethiopia's Personal Data Protection Proclamation No. 1321/2024 restricts transferring
personal data abroad. Shippers' and drivers' IDs, licences, phone numbers and GPS positions are personal
data, so keep the server, the file storage and the backups inside Ethiopia. Get legal confirmation for anything that
still leaves the country (e.g. e-mail through a foreign SMTP provider, SMS gateways).

## 1. Server

| Load | CPU / RAM | Disk |
|---|---|---|
| Pilot (up to ~50 trucks) | 2 vCPU / 4 GB | 80 GB SSD |
| Production (a few hundred trucks) | 4 vCPU / 8 GB | 200 GB SSD + separate backup disk |

- Ubuntu 24.04 LTS (or Debian 12), with Docker Engine and the Compose plugin installed.
- Two DNS A records pointing at the server: `api.<your-domain>` and `files.<your-domain>`.
- Firewall: open 22 (SSH, preferably only from your office IP), 80 and 443. Nothing else.
- Set the server clock to sync with NTP (`timedatectl set-ntp true`). Tokens compare app and DB times.

## 2. First deploy

```bash
git clone <repo> /opt/wetruck && cd /opt/wetruck
cp .env.production.example .env.production && chmod 600 .env.production
nano .env.production          # fill in every CHANGE_ME, the domains and the SMTP account
alias dc='docker compose --env-file .env.production -f docker-compose.prod.yml'
```

Get the TLS certificate before nginx starts for the first time (nginx needs the certificate files):

```bash
dc run --rm -p 80:80 certbot certonly --standalone \
    -d api.example.et -d files.example.et --email ops@example.et --agree-tos --no-eff-email
```

Start everything:

```bash
dc up -d --build
dc ps                          # all services "running"; migrate "exited (0)"
dc logs -f api worker scheduler
curl https://api.example.et/api/v1/health/health
```

What happens on start:
1. `db` and `storage` start.
2. `migrate` runs `alembic upgrade head` once. The first run also creates the admin account from `ADMIN_*`.
3. `api`, `worker` and `scheduler` start. The first one up creates the private bucket (`S3_AUTO_CREATE_BUCKET`).

One-off steps after the first deploy:

```bash
# Check existing documents with the new verification rules
dc exec worker python -c "from src.job_queue.postgres_queue import enqueue_sync; print(enqueue_sync('verification_backfill', {}))"
# Seed the default geofences (as CS, through the API): POST /api/v1/cs/tracking/geofences/seed-defaults
```

Then sign in as the admin, change the password and set `BOOTSTRAP_ADMIN=false`.

## 3. Frontends

Build the shipper, transporter and back-office apps with `NEXT_PUBLIC_API_URL=https://api.example.et`.
Then add their exact origins to `CORS_ORIGINS`. Set `PUBLIC_BASE_URL` (backend) and
`NEXT_PUBLIC_PUBLIC_BASE_URL` (shipper) to the marketing site that serves `/track/{tracking_number}`. If a
frontend is on a different site than the API (another registrable domain), set `AUTH_COOKIE_SAMESITE=none`.

## 4. TLS renewal

Let's Encrypt certificates last 90 days. Renew from the host's crontab (`crontab -e`):

```
0 3 * * 1 cd /opt/wetruck && docker compose --env-file .env.production -f docker-compose.prod.yml run --rm certbot renew --webroot -w /var/www/certbot --quiet && docker compose --env-file .env.production -f docker-compose.prod.yml exec nginx nginx -s reload
```

## 5. Backups and restore

- **Database:** the `backup` service writes `backups/<db>-<timestamp>.dump` every night at `BACKUP_TIME`.
  It keeps `BACKUP_RETENTION_DAYS` days. Take one by hand with `dc exec backup sh /backup.sh now`.
- **Files:** uploaded documents live in the `storage-data` volume. The same `backup` service archives it
  nightly to `backups/files-<timestamp>.tar.gz`, keeping `FILES_BACKUP_RETENTION_DAYS` days. To restore:
  `dc stop storage api worker scheduler`, unpack the archive into the volume
  (`docker run --rm -v wetruck_storage-data:/data -v "$PWD/backups:/b" alpine sh -c 'rm -rf /data/* && tar -xzf /b/files-<timestamp>.tar.gz -C /data'`),
  then `dc up -d`. Restore the database dump from the same night so documents and rows match.
- **Off the server:** copy `backups/` and the files mirror to a second machine or disk in Ethiopia
  every night (e.g. `rsync` over SSH, or an external USB/NAS in the office). A backup on the same disk
  as the database doesn't survive a disk failure.

**Restore drill (do it once before going live, then every quarter).** It restores into a separate
database, so the live system keeps running (`wetruck` is `DB_USERNAME`):

```bash
dc exec -T db dropdb -U wetruck wetruck_restore_test 2>/dev/null; \
dc exec -T db createdb -U wetruck wetruck_restore_test
dc exec -T db pg_restore -U wetruck -d wetruck_restore_test --no-owner < backups/<file>.dump
dc exec db psql -U wetruck -d wetruck_restore_test -c "select count(*) from ship;"
dc exec -T db dropdb -U wetruck wetruck_restore_test
```

To really restore, restore into `DB_NAME` instead, after `dropdb`/`createdb` with the app stopped.

## 6. Updating

```bash
cd /opt/wetruck && git pull
dc exec backup sh /backup.sh now   # backup before every migration
dc up -d --build                   # migrate runs again, then the app restarts
```

Workers finish running jobs before stopping (up to 60 seconds). Jobs interrupted harder than that are
retried after `JOB_LOCK_TIMEOUT_SECONDS`.

## 7. Background jobs

- Any code that "publishes to SQS" now inserts a row into `job_queue`. The `worker` claims rows with
  `FOR UPDATE SKIP LOCKED`, so you can run more workers (`dc up -d --scale worker=2`).
- Failures are retried with backoff (30 s, 1 min, 2 min, ... up to 1 h). After `JOB_MAX_ATTEMPTS` the
  job is left with `status='failed'` (dead letter). Finished jobs are deleted after `JOB_RETENTION_DAYS`.
- Periodic jobs (Addis Ababa time) are set in `src/scheduler.py`. Change one with an env var, e.g.
  `SCHEDULE_DEMURRAGE_CHECK=daily@07:00`, `SCHEDULE_SHIPMENT_GPS_TRACKER=every:120`, or `=off`.
- Inspect the queue:

```sql
-- dc exec db psql -U wetruck -d wetruck
select job_type, status, count(*) from job_queue group by 1, 2 order by 1, 2;
select id, job_type, attempts, left(last_error, 200) from job_queue where status = 'failed' order by id desc limit 20;
update job_queue set status = 'queued', attempts = 0, run_at = now() where id = <id>;   -- retry one
```

## 8. Monitoring basics

- `dc ps` and `dc logs --since 1h api worker` (logs are JSON, rotated at 5 × 20 MB per service).
- Watch the health URL with an uptime monitor (e.g. Uptime Kuma on another machine), alerting by
  Telegram/SMS.
- Watch disk space (`df -h`), the `backups/` folder (a new file every night) and failed jobs (query above).
- Optional tracing: run SigNoz or another OpenTelemetry collector *inside Ethiopia* and set
  `OTEL_EXPORTER_OTLP_ENDPOINT`. Without it, tracing is off.

## 9. Running it locally

```bash
docker run -d --name wetruck-storage -p 8333:8333 chrislusf/seaweedfs:4.50 server -dir=/data -s3 -s3.port=8333
```

Without `-s3.config` SeaweedFS accepts any credentials, which is fine on a laptop only.
In `.env`: `S3_ENDPOINT_URL=http://localhost:8333`, `AWS_ACCESS_KEY_ID=dev`, `AWS_SECRET_ACCESS_KEY=dev`,
`S3_AUTO_CREATE_BUCKET=true`, and either `RUN_EMBEDDED_WORKER=true` (jobs run inside `uvicorn`) or run
`python -m src.worker` and `python -m src.scheduler` in two more terminals.

## Notes

- **Why SeaweedFS.** MinIO no longer publishes free Docker images (the `minio/minio` repository is gone
  from Docker Hub). SeaweedFS is Apache-2.0 and speaks the same S3 API. Any S3-compatible server works with
  the same settings (`S3_ENDPOINT_URL`, path-style), e.g. Garage or RustFS. `STORAGE_BACKEND=minio` still
  works as an alias for `selfhosted`.
- **Storage credentials.** `S3_ACCESS_KEY` / `S3_SECRET_KEY` in `.env.production` are written into the
  storage server's identity file at start; it's the only identity and anonymous requests are refused.
  Changing them only needs `dc up -d` (storage and the app restart with the new pair).
- The API container must only be reachable through nginx: it trusts `X-Forwarded-For`
  (`FORWARDED_ALLOW_IPS=*`) to get client IPs for the login rate limits.
