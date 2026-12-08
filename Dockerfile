# Copyright (C) 2026 Tobias Leingruber
# SPDX-License-Identifier: AGPL-3.0-only
#
# ads-pilot-mcp as an HTTP service (e.g. Cloud Run). No authentication yet: do not expose it publicly.
# Profiles are never baked in; mount one at /profiles (e.g. from Secret Manager).

ARG PYTHON_IMAGE=python:3.12-slim-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM ${PYTHON_IMAGE}
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /profiles /var/lib/ads-pilot/logs \
    && chown app:app /var/lib/ads-pilot/logs
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    ADS_PILOT_TRANSPORT=http \
    ADS_PILOT_HOST=0.0.0.0 \
    PORT=8080 \
    ADS_PILOT_LOG_FORMAT=json \
    ADS_PILOT_PROFILES_DIR=/profiles \
    ADS_PILOT_LOG_DIR=/var/lib/ads-pilot/logs
USER app
EXPOSE 8080
CMD ["ads-pilot-mcp"]
