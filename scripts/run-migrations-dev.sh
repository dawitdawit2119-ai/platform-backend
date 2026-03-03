#!/usr/bin/env bash
# Run Alembic migrations against the DEV database using credentials from AWS Secrets Manager.
# Requires: AWS CLI, jq, and Python env with alembic + project deps. Run from repo root.
# Usage: from platform-backend: ./scripts/run-migrations-dev.sh
set -e

AWS_REGION="${AWS_REGION:-us-east-1}"
SECRET_ID="${SECRET_ID:-backend-dev}"

echo "Fetching dev DB credentials from Secrets Manager (${SECRET_ID})..."
SECRET_JSON=$(aws secretsmanager get-secret-value --secret-id "$SECRET_ID" --region "$AWS_REGION" --query SecretString --output text)

export ENV=DEV
export DB_HOST=$(echo "$SECRET_JSON" | jq -r '.DB_HOST // empty')
export DB_NAME=$(echo "$SECRET_JSON" | jq -r '.DB_NAME // empty')
export DB_USERNAME=$(echo "$SECRET_JSON" | jq -r '.DB_USER // empty')
export DB_PASSWORD=$(echo "$SECRET_JSON" | jq -r '.DB_PASS // empty')
export DB_PORT=$(echo "$SECRET_JSON" | jq -r '.DB_PORT // "5432"')

if [[ -z "$DB_HOST" || -z "$DB_NAME" || -z "$DB_USERNAME" ]]; then
  echo "ERROR: Missing DB_HOST, DB_NAME, or DB_USER in secret."
  exit 1
fi

echo "Running migrations (DB host: $DB_HOST, DB: $DB_NAME)..."
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# Requires project venv activated (alembic installed) or: pip install alembic psycopg2-binary
alembic upgrade head
echo "Done. Current revision: $(alembic current 2>/dev/null || true)"
