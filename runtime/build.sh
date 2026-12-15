#!/bin/sh
# Build a runtime image from verified, pinned browser archives.
#   runtime/build.sh camoufox   [linux/amd64|linux/arm64]  [tag]
#   runtime/build.sh fpchromium [linux/amd64]              [tag]
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
. "$ROOT/runtime/engines.lock"
TARGET=${1:?camoufox or fpchromium}
PLATFORM=${2:-linux/amd64}
CACHE=${PH_ENGINE_CACHE:-$HOME/.cache/ph-engines}
mkdir -p "$CACHE"

fetch() { # url file sha256
  if [ ! -f "$CACHE/$2" ]; then
    curl -fL --retry 5 -o "$CACHE/$2.part" "$1"
    mv "$CACHE/$2.part" "$CACHE/$2"
  fi
  echo "$3  $CACHE/$2" | shasum -a 256 -c -
}

case "$TARGET" in
  camoufox)
    case "$PLATFORM" in
      linux/amd64) A=x86_64; SUM=$CAMOUFOX_SHA256_AMD64 ;;
      linux/arm64) A=arm64; SUM=$CAMOUFOX_SHA256_ARM64 ;;
      *) echo "unsupported platform $PLATFORM" >&2; exit 1 ;;
    esac
    Z="camoufox-$CAMOUFOX_BROWSER-lin.$A.zip"
    fetch "$CAMOUFOX_URL_BASE/$Z" "$Z" "$SUM"
    TAG=${3:-ph-runtime-camoufox:dev-${PLATFORM#linux/}}
    ;;
  fpchromium)
    [ "$PLATFORM" = linux/amd64 ] || { echo "fingerprint-chromium is linux/amd64 only" >&2; exit 1; }
    F=$(basename "$FPCHROMIUM_URL")
    fetch "$FPCHROMIUM_URL" "$F" "$FPCHROMIUM_SHA256_AMD64"
    TAG=${3:-ph-runtime-fpchromium:dev-amd64}
    ;;
  *) echo "unknown target $TARGET" >&2; exit 1 ;;
esac

SRC_SHA=$(python3 "$ROOT/runtime/source_digest.py")
docker build --platform "$PLATFORM" --target "$TARGET" \
  --label "ph.source_sha256=$SRC_SHA" --label "ph.target=$TARGET" \
  --build-context engines="$CACHE" \
  --build-arg CAMOUFOX_BROWSER="$CAMOUFOX_BROWSER" \
  --build-arg CAMOUFOX_SHA256_AMD64="$CAMOUFOX_SHA256_AMD64" \
  --build-arg CAMOUFOX_SHA256_ARM64="$CAMOUFOX_SHA256_ARM64" \
  --build-arg FPCHROMIUM_VERSION="$FPCHROMIUM_VERSION" \
  --build-arg FPCHROMIUM_SHA256_AMD64="$FPCHROMIUM_SHA256_AMD64" \
  -f "$ROOT/runtime/images/Dockerfile" -t "$TAG" "$ROOT"
docker image inspect "$TAG" --format '{{.Id}} {{.Architecture}} source={{index .Config.Labels "ph.source_sha256"}}'
