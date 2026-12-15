#!/bin/sh
set -eu
umask 077
for d in state uploads traces tmp cookies home; do mkdir -p "/run/ph/$d"; done
export HOME=/run/ph/home
export TMPDIR=/run/ph/tmp
export CAMOFOX_PROFILE_DIR=/run/ph/state
export CAMOFOX_UPLOADS_DIR=/run/ph/uploads
export CAMOFOX_TRACES_DIR=/run/ph/traces
export CAMOFOX_COOKIES_DIR=/run/ph/cookies
if [ "$#" -gt 0 ]; then exec "$@"; fi
exec node --max-old-space-size="${MAX_OLD_SPACE_SIZE:-256}" /app/server.js
