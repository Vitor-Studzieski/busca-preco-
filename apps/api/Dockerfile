FROM ghcr.io/astral-sh/uv:0.11.31 AS uv

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=project.settings \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

COPY --from=uv /uv /uvx /bin/
COPY pyproject.toml uv.lock ./
ARG INSTALL_DEV=0
RUN if [ "$INSTALL_DEV" = 1 ]; then uv sync --frozen --no-install-project; \
    else uv sync --frozen --no-dev --no-install-project; fi

ARG INSTALL_BROWSER=0
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright
RUN if [ "$INSTALL_BROWSER" = 1 ]; then \
    apt-get update && apt-get install -y --no-install-recommends libatomic1 && python -m playwright install --with-deps --only-shell chromium && \
    chmod -R a+rX /opt/ms-playwright && rm -rf /var/lib/apt/lists/*; fi

COPY apps/api ./apps/api
COPY data/imports ./data/imports
COPY infra/container-entrypoint.sh ./infra/container-entrypoint.sh

WORKDIR /app/apps/api
RUN chmod 755 /app/infra/container-entrypoint.sh \
    && DATABASE_URL=postgresql://build:build@localhost:5432/build \
    DJANGO_SECRET_KEY=build-only-not-for-production DJANGO_DEBUG=false \
    python manage.py collectstatic --noinput

RUN useradd --create-home --shell /usr/sbin/nologin app \
    && chown -R app:app /app
USER app

EXPOSE 8000
ENTRYPOINT ["/app/infra/container-entrypoint.sh"]
CMD ["serve"]
