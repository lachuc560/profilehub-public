#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ ! -f deploy/.env ]]; then
  echo "ERROR: deploy/.env not found." >&2
  exit 1
fi
if [[ ! -f secrets/master.key ]]; then
  echo "ERROR: secrets/master.key not found." >&2
  exit 1
fi

if [[ "${1:-}" == "--pull" ]]; then
  git fetch origin main
  git reset --hard origin/main
fi

DOCKER="docker"
if ! docker info >/dev/null 2>&1; then
  DOCKER="sudo docker"
fi

chmod 600 deploy/.env
mkdir -p data/pgdata data/objects data/state
sudo chown -R 1000:1000 data/objects data/state
sudo chown 1000:1000 secrets/master.key
sudo chmod 600 secrets/master.key

set -a
# shellcheck disable=SC1091
source deploy/.env
set +a

GATEWAY_BIND="${PROFILEHUB_GATEWAY_BIND:-127.0.0.1}"
GATEWAY_PORT="${PROFILEHUB_GATEWAY_PORT:-18080}"
HEALTH_HOST="$GATEWAY_BIND"
if [[ "$HEALTH_HOST" == "0.0.0.0" ]]; then
  HEALTH_HOST="127.0.0.1"
fi

$DOCKER compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build --remove-orphans

echo "Waiting for gateway health on ${HEALTH_HOST}:${GATEWAY_PORT}..."
for i in $(seq 1 30); do
  if curl -fsS "http://${HEALTH_HOST}:${GATEWAY_PORT}/api/v1/health" >/dev/null 2>&1; then
    echo "Gateway healthy."
    curl -fsS "http://${HEALTH_HOST}:${GATEWAY_PORT}/api/v1/client/version" || true
    echo
    exit 0
  fi
  sleep 2
done

echo "ERROR: Gateway failed health check after 60s." >&2
$DOCKER compose -f deploy/docker-compose.yml --env-file deploy/.env ps
exit 1
