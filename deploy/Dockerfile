# syntax=docker/dockerfile:1

FROM node:22-alpine AS web-builder
WORKDIR /src/web
COPY web/package.json web/pnpm-lock.yaml ./
RUN corepack enable && corepack prepare pnpm@11.25.0 --activate \
    && pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm run build

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 profilehub \
    && useradd --uid 1000 --gid 1000 --create-home --shell /bin/sh profilehub

WORKDIR /app
COPY backend /app/backend
COPY --from=web-builder /src/web/dist /app/web/dist

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir \
        -e /app/backend \
        "aiohttp>=3.9,<4" \
        "requests[socks]>=2.32,<3" \
        "boto3==1.40.70" \
        "Telethon==1.46.0" \
        "python-multipart==0.0.34" \
        "httpx>=0.27" \
        "psutil==7.1.0" \
    && mkdir -p /data/objects /data/state \
    && chown -R 1000:1000 /app /data

WORKDIR /app/backend
USER 1000:1000
