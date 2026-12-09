# syntax=docker/dockerfile:1

FROM node:24-alpine AS ui-builder

ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0

RUN corepack enable && corepack prepare pnpm@11.24.0 --activate

WORKDIR /build/ui

COPY ui/package.json ui/pnpm-lock.yaml ui/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile

COPY ui/index.html ui/tsconfig.json ui/vite.config.ts ./
COPY ui/src ./src
RUN pnpm build

FROM python:3.12-slim AS runtime

COPY --from=ghcr.io/astral-sh/uv:0.12.4 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_NO_CACHE=1 \
    TRACEGUARD_PUBLIC_DEMO=true \
    TRACEGUARD_ALLOW_LIVE_JUDGE=false \
    TRACEGUARD_ALLOW_REMOTE_JUDGE=false \
    TRACEGUARD_DB_PATH=/tmp/traceguard.db \
    TRACEGUARD_UI_DIST=/app/ui/dist \
    TRACEGUARD_HOST=0.0.0.0 \
    WEB_CONCURRENCY=1 \
    PORT=8420

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY --from=ui-builder /build/ui/dist /app/ui/dist

RUN uv sync --frozen --no-dev --no-editable --no-cache && \
    rm -rf /root/.cache /tmp/* && \
    useradd --system --create-home --uid 10001 appuser

EXPOSE 8420

USER appuser

CMD ["sh", "-c", "exec /app/.venv/bin/uvicorn traceguard.server:create_app --factory --host 0.0.0.0 --port \"${PORT:-8420}\" --workers 1 --no-proxy-headers --no-access-log"]
