#!/usr/bin/env bash
# Updates Grove on the server: back up, get the new code, rebuild, restart, check health.
# Usage, on the server, from the grove folder:  bash deploy/update.sh
# GitHub also runs it after each push to main (.github/workflows/deploy.yml).
set -euo pipefail

HEALTH_URL="http://127.0.0.1:8000/health"
# Grove needs a little while to start (migrations, connectors), so check for up to 3 minutes.
HEALTH_TRIES=36
HEALTH_WAIT_SECONDS=5

cd "$(dirname "$0")/.."

echo "==> Backing up first, so a bad update can be undone"
# -T: no terminal needed, so this also works when GitHub runs it (automatic deploys).
docker compose run --rm -T backup

echo "==> Getting the new code"
git pull --ff-only

echo "==> Rebuilding and restarting (migrations run by themselves)"
docker compose up -d --build

echo "==> Waiting for Grove to be healthy"
for _ in $(seq "${HEALTH_TRIES}"); do
  if curl -fsS "${HEALTH_URL}" > /dev/null 2>&1; then
    echo "Grove is up."
    docker compose ps
    exit 0
  fi
  sleep "${HEALTH_WAIT_SECONDS}"
done

echo "Grove did not become healthy. Look at:  docker compose logs --tail=100 grove worker" >&2
exit 1
