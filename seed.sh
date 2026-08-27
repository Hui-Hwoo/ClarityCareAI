#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg2://guidelines:guidelines@localhost:55432/guidelines}"

echo "applying migrations"
uv run alembic upgrade head

echo "restoring catalog snapshot"
uv run python seed/load_seed.py
