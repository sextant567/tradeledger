FROM node:24-bookworm-slim AS frontend
LABEL org.tradeledger.build=true
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
LABEL org.tradeledger.build=true
COPY --from=ghcr.io/astral-sh/uv:0.11.2 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY tradeledger/ ./tradeledger/
COPY --from=frontend /src/frontend/dist ./frontend/dist
RUN mkdir -p data/journal_cache && chown 10001:10001 data/journal_cache
USER 10001:10001
CMD [".venv/bin/uvicorn", "tradeledger.server:app", "--host", "0.0.0.0", "--port", "8100"]
