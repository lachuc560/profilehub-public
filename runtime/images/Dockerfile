# syntax=docker/dockerfile:1.7
# Runtime images for both engines (ADR-002). Build with runtime/build.sh, which
# supplies the verified browser archives as the named build context "engines".
#   target camoufox    -> ph-runtime-camoufox     (linux/amd64, linux/arm64 dev)
#   target fpchromium  -> ph-runtime-fpchromium   (linux/amd64 only)
# Build context: profilehub/ (repo root). Layers are ordered heavy -> light so
# a code change only rebuilds the last layers.

FROM python:3.12-slim-trixie AS base
ARG TARGETARCH
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb x11vnc tini procps ca-certificates xz-utils unzip \
      fonts-liberation fonts-dejavu-core fonts-noto-core fonts-noto-color-emoji fontconfig \
      libegl1 libgl1-mesa-dri libgbm1 \
    && rm -rf /var/lib/apt/lists/*

COPY runtime/requirements-runtime.txt /tmp/requirements-runtime.txt
# indexed-zstd (via fpgen) ships no wheel for every arch: build it, then drop the toolchain.
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libzstd-dev \
    && pip install --require-hashes -r /tmp/requirements-runtime.txt \
    && apt-get purge -y --auto-remove build-essential libzstd-dev \
    && rm -rf /var/lib/apt/lists/* /tmp/requirements-runtime.txt
# fpgen's model is fetched on first use (pinned by sha256 in camoufox's
# fpgen-model.json). Fetch and decompress it now, so the read-only container
# never downloads or writes it.
RUN python -c "from camoufox.fpgen_model import ensure_fpgen_model; ensure_fpgen_model()" \
    && python -c "from camoufox.fingerprints import generate_fingerprint; generate_fingerprint(os='windows')" \
    && chmod -R a+rX /usr/local/lib/python3.12/site-packages/fpgen
RUN useradd --create-home --uid 10001 ph \
    && mkdir -p /run/ph/profile && chown -R ph:ph /run/ph && chmod 0700 /run/ph /run/ph/profile
ENV HOME=/run/ph/home TMPDIR=/run/ph/tmp DISPLAY=:99 PH_PROFILE_DIR=/run/ph/profile

# ---------------------------------------------------------------- camoufox
FROM base AS camoufox
ARG CAMOUFOX_BROWSER
ARG CAMOUFOX_SHA256_AMD64
ARG CAMOUFOX_SHA256_ARM64
RUN python -m playwright install-deps firefox && rm -rf /var/lib/apt/lists/*
RUN --mount=type=bind,from=engines,source=.,target=/engines \
    set -eu; \
    case "${TARGETARCH}" in \
      amd64) ARCH=x86_64; SUM="${CAMOUFOX_SHA256_AMD64}" ;; \
      arm64) ARCH=arm64; SUM="${CAMOUFOX_SHA256_ARM64}" ;; \
      *) echo "unsupported arch ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    ZIP="/engines/camoufox-${CAMOUFOX_BROWSER}-lin.${ARCH}.zip"; \
    echo "${SUM}  ${ZIP}" | sha256sum -c -; \
    mkdir -p /opt/camoufox; \
    (unzip -q "${ZIP}" -d /opt/camoufox || true); \
    test -x /opt/camoufox/camoufox-bin; \
    grep -q "^Version=" /opt/camoufox/application.ini; \
    chmod -R a+rX /opt/camoufox
# The library must never fetch a browser, addon or GeoIP database at run time.
ENV CAMOUFOX_EXECUTABLE_PATH=/opt/camoufox/camoufox-bin PH_ENGINE=camoufox
COPY backend/pyproject.toml /opt/ph/backend/pyproject.toml
COPY backend/profilehub /opt/ph/backend/profilehub
RUN pip install --no-deps /opt/ph/backend && rm -rf /opt/ph/backend/build
COPY --chmod=0755 runtime/images/entrypoint.sh /usr/local/bin/ph-entrypoint
USER ph
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/ph-entrypoint"]

# -------------------------------------------------------------- fpchromium
FROM base AS fpchromium
ARG FPCHROMIUM_VERSION
ARG FPCHROMIUM_SHA256_AMD64
RUN test "${TARGETARCH}" = "amd64" || { echo "fingerprint-chromium has no Linux ${TARGETARCH} build" >&2; exit 1; }
RUN python -m playwright install-deps chromium && rm -rf /var/lib/apt/lists/*
RUN --mount=type=bind,from=engines,source=.,target=/engines \
    set -eu; \
    TAR="/engines/ungoogled-chromium-${FPCHROMIUM_VERSION}-1-x86_64_linux.tar.xz"; \
    echo "${FPCHROMIUM_SHA256_AMD64}  ${TAR}" | sha256sum -c -; \
    mkdir -p /opt/fpchromium; \
    tar -xJf "${TAR}" -C /opt/fpchromium --no-same-owner; \
    test -x "/opt/fpchromium/ungoogled-chromium-${FPCHROMIUM_VERSION}-1-x86_64_linux/chrome"; \
    chmod -R a+rX /opt/fpchromium
ENV FPCHROMIUM_EXECUTABLE_PATH=/opt/fpchromium/ungoogled-chromium-${FPCHROMIUM_VERSION}-1-x86_64_linux/chrome \
    PH_ENGINE=fingerprint_chromium
COPY backend/pyproject.toml /opt/ph/backend/pyproject.toml
COPY backend/profilehub /opt/ph/backend/profilehub
RUN pip install --no-deps /opt/ph/backend && rm -rf /opt/ph/backend/build
COPY --chmod=0755 runtime/images/entrypoint.sh /usr/local/bin/ph-entrypoint
USER ph
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/ph-entrypoint"]
