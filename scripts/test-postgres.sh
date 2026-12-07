#!/bin/sh
# Run the test suite against a throwaway PostgreSQL 16 (needs Docker). Usage: scripts/test-postgres.sh [pytest args]
set -eu
cd "$(dirname "$0")/.."
NET=balseva-pgtest
docker network create "$NET" >/dev/null 2>&1 || true
docker rm -f balseva-pgtest-db >/dev/null 2>&1 || true
docker run -d --name balseva-pgtest-db --network "$NET" -e POSTGRES_USER=t -e POSTGRES_PASSWORD=t -e POSTGRES_DB=t postgres:16 >/dev/null
trap 'docker rm -f balseva-pgtest-db >/dev/null 2>&1; docker network rm "$NET" >/dev/null 2>&1' EXIT
docker build -q -t balseva-app . >/dev/null
printf 'FROM balseva-app\nUSER root\nRUN pip install --no-cache-dir pytest==9.2.0\n' | docker build -q -t balseva-test - >/dev/null
until docker exec balseva-pgtest-db pg_isready -U t -d t >/dev/null 2>&1; do sleep 1; done
docker run --rm --network "$NET" -v "$PWD":/app \
  -e TEST_DATABASE_URL=postgresql+psycopg://t:t@balseva-pgtest-db:5432/t \
  balseva-test python -m pytest -p no:cacheprovider -o addopts= -q "$@"
