#!/bin/sh
# DEV control plane on http://127.0.0.1:8080 (reads .dev/profilehub.env, mode 0600).
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
export PROFILEHUB_ENV_FILE="$ROOT/.dev/profilehub.env"
export PYTHONPATH="$ROOT/backend"
exec "$ROOT/backend/.venv/bin/python" -m uvicorn --factory profilehub.api.app:create_app \
  --host 127.0.0.1 --port "${PORT:-8080}" --no-access-log
