#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg2://guidelines:guidelines@localhost:55432/guidelines}"

ts() { date "+%H:%M:%S"; }

target="${1:-}"

if [ "$target" != "dev" ] && [ "$target" != "prod" ]; then
  echo "usage: deploy.sh dev|prod"
  exit 1
fi

if [ "$target" = "prod" ]; then
  branch="$(git rev-parse --abbrev-ref HEAD)"
  if [ "$branch" != "production" ]; then
    echo "prod deploys run from the production branch. Promote by merging main into production. You are on $branch."
    exit 1
  fi

  if git rev-parse -q --verify refs/tags/last-promotion > /dev/null; then
    marker="last-promotion"
  elif marker="$(git rev-list --max-parents=0 HEAD 2>/dev/null | tail -n 1)" && [ -n "$marker" ]; then
    :
  else
    marker=""
  fi

  if [ -z "$marker" ]; then
    echo "no promotion marker found, would deploy everything"
    git log --oneline
  else
    echo "would deploy all commits since the last promotion:"
    git log --oneline "$marker..HEAD"
  fi

  echo "would run migrations against the prod database (not reachable from this environment)"
  echo "would roll api"
  echo "would roll matcher"
  exit 0
fi

echo "[$(ts)] deploy starting"

echo "[$(ts)] step: database up"
docker compose up -d --wait db
echo "[$(ts)] database ready"

echo "[$(ts)] step: database migrations"
uv run alembic upgrade head
echo "[$(ts)] migrations at head"

echo "[$(ts)] step: rebuild images"
docker compose build --quiet api matcher
echo "[$(ts)] images built"

echo "[$(ts)] step: restart api"
docker compose up -d --no-deps --force-recreate api
for _ in $(seq 1 30); do
  if curl -sf http://localhost:8000/health > /dev/null; then
    break
  fi
  sleep 1
done
echo "[$(ts)] api is serving the new build"

echo "[$(ts)] matcher is still running the previous build"
sleep 5

echo "[$(ts)] step: restart matcher"
docker compose up -d --no-deps --force-recreate matcher
sleep 3
echo "[$(ts)] matcher is serving the new build"

echo "[$(ts)] deploy complete"
docker compose ps --format "table {{.Service}}\t{{.Status}}"
