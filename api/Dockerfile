# Foundry API (FastAPI). Build context: backend/
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /srv

FROM base AS builder
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY alembic.ini ./
COPY alembic ./alembic

FROM base AS production
# Fixed non-root uid so volume/permission policy is predictable on ECS/EKS.
RUN useradd --system --uid 10001 --no-create-home foundry
COPY --from=builder --chown=foundry /srv/.venv /srv/.venv
COPY --from=builder --chown=foundry /srv/app /srv/app
COPY --from=builder --chown=foundry /srv/alembic.ini /srv/alembic.ini
COPY --from=builder --chown=foundry /srv/alembic /srv/alembic
COPY --chown=foundry docker-entrypoint.sh /srv/docker-entrypoint.sh
ENV PATH="/srv/.venv/bin:$PATH" PORT=8000
USER foundry
EXPOSE 8000
# 127.0.0.1, not localhost: IPv6 resolution breaks healthchecks on Alpine-style images.
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"
# --no-access-log: access logging is done by RequestContextMiddleware (path only, never the query string).
ENTRYPOINT ["/srv/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers", "--timeout-graceful-shutdown", "5"]
