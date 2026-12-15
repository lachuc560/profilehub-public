# syntax=docker/dockerfile:1.7
# Build context: profilehub/ (repo root). Build with runtime/ph-camofox/build.sh: it fetches the
# official Camoufox release zip into a host cache, and this Dockerfile re-verifies the sha256 pinned
# in runtime/ph-camofox/camoufox.lock before unpacking (named build context "camoufox").
FROM node:22-trixie-slim

ARG CAMOUFOX_VERSION
ARG CAMOUFOX_RELEASE
ARG CAMOUFOX_SHA256_AMD64
ARG CAMOUFOX_SHA256_ARM64
ARG TARGETARCH

RUN apt-get update && apt-get install -y --no-install-recommends \
      libgtk-3-0 libdbus-glib-1-2 libxt6 libasound2 libx11-xcb1 libxcomposite1 libxcursor1 \
      libxdamage1 libxfixes3 libxi6 libxrandr2 libxrender1 libxss1 libxtst6 \
      libegl1 libgl1-mesa-dri libgbm1 \
      xvfb x11vnc novnc python3-websockify \
      fonts-liberation fonts-noto-color-emoji fontconfig \
      ca-certificates curl unzip procps tini \
    && rm -rf /var/lib/apt/lists/*

RUN --mount=type=bind,from=camoufox,source=.,target=/camoufox-src \
    set -eu; \
    case "${TARGETARCH}" in \
      amd64) ARCH=x86_64; SUM="${CAMOUFOX_SHA256_AMD64}" ;; \
      arm64) ARCH=arm64; SUM="${CAMOUFOX_SHA256_ARM64}" ;; \
      *) echo "unsupported arch ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    test -n "${SUM}"; \
    ZIP="/camoufox-src/camoufox-${CAMOUFOX_VERSION}-${CAMOUFOX_RELEASE}-lin.${ARCH}.zip"; \
    echo "${SUM}  ${ZIP}" | sha256sum -c -; \
    mkdir -p /opt/camoufox; \
    (unzip -q "${ZIP}" -d /opt/camoufox || true); \
    printf '{"version":"%s","release":"%s"}\n' "${CAMOUFOX_VERSION}" "${CAMOUFOX_RELEASE}" > /opt/camoufox/version.json; \
    chmod -R a+rX /opt/camoufox; \
    test -x /opt/camoufox/camoufox-bin

WORKDIR /app
COPY vendor/camofox-browser/package.json vendor/camofox-browser/package-lock.json ./
RUN apt-get update && apt-get install -y --no-install-recommends build-essential python3 \
    && npm ci --omit=dev --ignore-scripts --no-audit --no-fund \
    && npm rebuild better-sqlite3 \
    && apt-get purge -y --auto-remove build-essential \
    && rm -rf /var/lib/apt/lists/* /root/.npm

COPY vendor/camofox-browser/server.js ./
COPY vendor/camofox-browser/lib/ ./lib/
COPY vendor/camofox-browser/mcp/ ./mcp/
COPY vendor/camofox-browser/plugins/ ./plugins/
COPY runtime/ph-camofox/camofox.config.json ./camofox.config.json
COPY runtime/ph-camofox/entrypoint.sh /usr/local/bin/ph-entrypoint
COPY runtime/ph-camofox/tools/ /opt/ph/tools/

RUN useradd --create-home --uid 10001 ph && chmod -R a+rX /app /opt/ph

ENV NODE_ENV=production \
    CAMOUFOX_INSTALL_DIR=/opt/camoufox \
    CAMOFOX_PORT=9377 \
    CAMOFOX_CRASH_REPORT_ENABLED=false \
    CAMOFOX_DISABLE_DEFAULT_ADDONS=1 \
    MAX_SESSIONS=1 \
    SESSION_TIMEOUT_MS=0 \
    BROWSER_IDLE_TIMEOUT_MS=0 \
    TAB_INACTIVITY_MS=2147483647

USER ph
EXPOSE 9377
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/ph-entrypoint"]
