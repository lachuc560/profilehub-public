#!/bin/sh
set -eu
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
. "$ROOT/runtime/ph-camofox/camoufox.lock"
TAG=${1:-ph-camofox:dev}
CACHE=${PH_CAMOUFOX_CACHE:-$HOME/.cache/ph-camoufox}
case "$(docker info --format '{{.Architecture}}')" in
  aarch64|arm64) ARCH=arm64; SUM=$CAMOUFOX_SHA256_ARM64 ;;
  x86_64|amd64) ARCH=x86_64; SUM=$CAMOUFOX_SHA256_AMD64 ;;
  *) echo "unsupported docker arch" >&2; exit 1 ;;
esac
[ -n "$SUM" ] || { echo "camoufox.lock has no sha256 for $ARCH" >&2; exit 1; }
ZIP="camoufox-$CAMOUFOX_VERSION-$CAMOUFOX_RELEASE-lin.$ARCH.zip"
mkdir -p "$CACHE"
if [ ! -f "$CACHE/$ZIP" ]; then
  curl -fL -o "$CACHE/$ZIP.part" "https://github.com/daijro/camoufox/releases/download/v$CAMOUFOX_VERSION-$CAMOUFOX_RELEASE/$ZIP"
  mv "$CACHE/$ZIP.part" "$CACHE/$ZIP"
fi
echo "$SUM  $CACHE/$ZIP" | shasum -a 256 -c -
docker build \
  --build-context camoufox="$CACHE" \
  --build-arg CAMOUFOX_VERSION="$CAMOUFOX_VERSION" \
  --build-arg CAMOUFOX_RELEASE="$CAMOUFOX_RELEASE" \
  --build-arg CAMOUFOX_SHA256_ARM64="$CAMOUFOX_SHA256_ARM64" \
  --build-arg CAMOUFOX_SHA256_AMD64="$CAMOUFOX_SHA256_AMD64" \
  -f "$ROOT/runtime/ph-camofox/Dockerfile" -t "$TAG" "$ROOT"
docker image inspect "$TAG" --format '{{.Id}} {{.Architecture}}'
