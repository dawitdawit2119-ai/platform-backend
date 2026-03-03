# DB migration: `gps_client_state` does not exist

## What happened

The error:

```text
psycopg2.errors.UndefinedTable: relation "gps_client_state" does not exist
```

occurs because the table **gps_client_state** is created by an Alembic migration that has **not been applied** to the dev database.

- **Migration:** `20260218T155748_15b9d93de115_wp_35_backend_api_card_truck_location_.py` (revision `15b9d93de115`)
- **Table:** `gps_client_state` (used by the GPS51 client for truck/shipment location)

Migrations are **not** run automatically when the Lambda starts:

1. In `main.py`, `lifespan=lifespan` is commented out, so `run_migrations()` is never called on API requests.
2. Even if it were, migrations only run when `ENABLE_AUTO_MIGRATION` is true in the backend secret, and they run only from that code path.

So the dev DB can be missing newer tables until migrations are run explicitly.

## Fix: run migrations against dev

Run the pending migrations against the **dev** database once (from a machine that has AWS credentials and can reach the dev DB).

### Option A: script (recommended)

From the **platform-backend** directory, with a Python environment that has `alembic` and project dependencies installed:

```bash
# Activate your venv if you use one, then:
chmod +x scripts/run-migrations-dev.sh
./scripts/run-migrations-dev.sh
```

The script reads `backend-dev` from AWS Secrets Manager and runs:

```bash
alembic upgrade head
```

So the revision that creates `gps_client_state` (and any other pending migrations) will be applied.

### Option B: manual

1. Get dev DB credentials from AWS Secrets Manager (secret `backend-dev`):  
   `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASS`, `DB_PORT`.
2. Set env vars (e.g. `DB_USERNAME`/`DB_PASSWORD` if your app expects those names).
3. From **platform-backend** root run:

   ```bash
   alembic upgrade head
   ```

After this, the `gps_client_state` table will exist and the error should stop.

### Option C: run SQL by hand (if you can’t run Alembic)

If you have direct DB access (e.g. psql or a SQL client) and prefer not to run Alembic, create the table and stamp the revision:

```sql
CREATE TABLE gps_client_state (
    token VARCHAR(255),
    server_id INTEGER,
    token_expires_at TIMESTAMP WITH TIME ZONE,
    last_query_time BIGINT NOT NULL,
    id SERIAL PRIMARY KEY,
    deleted BOOLEAN NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
);

-- So Alembic thinks this revision is applied (optional):
INSERT INTO alembic_version (version_num) VALUES ('15b9d93de115')
ON CONFLICT DO NOTHING;
```

Then restart the app/Lambda so it uses the new table.

## Verifying

- In the DB: `\dt gps_client_state` (psql) or check that the table exists.
- In the app: trigger the code path that uses `GpsClientStateRepository` (e.g. shipment GPS tracker job); it should no longer raise “relation gps_client_state does not exist”.

## Optional: run migrations on Lambda startup

If you want migrations to run when the API starts (e.g. first cold start), you can:

1. Re-enable the lifespan in `main.py` (`lifespan=lifespan`), **and**
2. Set `ENABLE_AUTO_MIGRATION=true` in the `backend-dev` secret.

Be aware: with multiple Lambda instances, use the advisory lock in `run_migrations()` (already there) so only one instance runs migrations; the rest will wait and then see the updated schema.
