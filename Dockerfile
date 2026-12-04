# syntax=docker/dockerfile:1.7
# PaliMind — local-first backend + web UI.
#
# The image listens on 0.0.0.0 inside the container so Docker can forward the
# port, but it publishes to 127.0.0.1 by default (see compose.yaml). Remote
# access requires PALIMIND_ALLOW_REMOTE=true and an explicit strong token.

ARG PYTHON_VERSION=3.12
ARG NODE_VERSION=22

# --- web UI ---------------------------------------------------------------
FROM node:${NODE_VERSION}-slim AS ui
WORKDIR /src
COPY packages/frontend/package.json packages/frontend/package-lock.json ./packages/frontend/
RUN npm ci --prefix packages/frontend --no-audit --no-fund
COPY packages/frontend ./packages/frontend
RUN npm run build --prefix packages/frontend

# --- python dependencies ---------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS deps
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1
ARG PALIMIND_EXTRAS=""
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential libffi-dev libgl1 libglib2.0-0 \
        libpango-1.0-0 libpangoft2-1.0-0 libcairo2 \
        libgdk-pixbuf-2.0-0 shared-mime-info fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY README.md ./
COPY packages/backend/pyproject.toml ./
COPY packages/backend/palimind ./palimind
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install ".${PALIMIND_EXTRAS}"

# --- runtime --------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS runtime
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tini ca-certificates libgl1 libglib2.0-0 \
        libpango-1.0-0 libpangoft2-1.0-0 libcairo2 \
        libgdk-pixbuf-2.0-0 shared-mime-info fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin palimind \
    && install -d -o palimind -g palimind /data /app

COPY --from=deps /opt/venv /opt/venv
COPY --from=ui /src/packages/frontend/dist /app/ui

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MALLOC_ARENA_MAX=4 \
    PALIMIND_HOME=/data \
    PALIMIND_UI_DIR=/app/ui \
    PALIMIND_ALLOW_REMOTE=false \
    PALIMIND_PORT=8000

USER palimind
WORKDIR /data

EXPOSE 8000

# The health endpoint is public and loopback-only inside the container.
HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD ["python", "-m", "palimind.healthcheck"]

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "palimind.api_server", "--host", "0.0.0.0", "--port", "8000"]
