# Grove's image: one image, three commands (see docker-compose.yml):
#   grove          the API server + Telegram bot
#   grove-worker   reminders, scheduled actions, the morning brief
#   alembic        database migrations, run once before the other two start

# The web app (web/) is built in its own stage; only its finished files reach the final image.
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

FROM python:3.12-slim

# uv installs the exact versions from uv.lock. Pinned so a new uv never changes a build.
COPY --from=ghcr.io/astral-sh/uv:0.11.24 /uv /usr/local/bin/uv

# Compile .pyc files at build time (faster start) and copy instead of hard-linking, since the
# uv cache is not in the final image.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, in their own layer: code changes then rebuild in seconds.
# All provider extras are installed, so switching provider is a config change, not a rebuild.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --extra all --no-install-project

COPY grove ./grove
COPY migrations ./migrations
COPY alembic.ini ./
COPY config ./config
COPY --from=web /web/dist ./web/dist
RUN uv sync --frozen --no-dev --extra all

# A non-root user, so a bug in Grove cannot change the system inside the container.
RUN useradd --create-home --uid 1000 grove \
    && mkdir -p /app/grove_data \
    && chown grove:grove /app/grove_data
USER grove

ENV PATH="/app/.venv/bin:$PATH" \
    APP_ENV=production \
    API_HOST=0.0.0.0
EXPOSE 8000
CMD ["grove"]
