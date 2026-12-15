#!/bin/sh
# Runtime container entrypoint: private files, one X display sized to the
# identity's screen, then the runner (which reads its launch spec on stdin).
set -eu
umask 077
mkdir -p /run/ph/home /run/ph/tmp /run/ph/profile
chmod 0700 /run/ph/home /run/ph/tmp /run/ph/profile 2>/dev/null || true

if [ "${PH_NO_DISPLAY:-0}" != "1" ]; then
  # PH_SCREEN is WxH from the identity; the display is the device's screen.
  Xvfb :99 -screen 0 "${PH_SCREEN:-1920x1080}x24" -nolisten tcp -ac >/run/ph/tmp/xvfb.log 2>&1 &
  i=0
  while [ ! -S /tmp/.X11-unix/X99 ] && [ $i -lt 100 ]; do
    sleep 0.1; i=$((i + 1))
  done
  [ -S /tmp/.X11-unix/X99 ] || { echo "PH:LAUNCH_FAILED {\"code\": \"display\", \"message\": \"Xvfb did not start\"}"; exit 5; }
fi

if [ "$#" -gt 0 ]; then exec "$@"; fi
exec python -m profilehub.runtime.runner
