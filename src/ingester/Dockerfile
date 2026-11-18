# Use the official Debian-hosted Python image (pinned to bookworm)
FROM python:3.12-slim-bookworm

# Prevent apt from showing prompts
ENV DEBIAN_FRONTEND=noninteractive

# Python wants UTF-8 locale
ENV LANG=C.UTF-8

# Tell Python to disable buffering so we don't lose any logs
ENV PYTHONUNBUFFERED=1

# uv settings: copy packages instead of hardlinking, precompile .pyc for faster startup,
# and keep the venv outside /app so the docker-compose code mount doesn't hide it
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/.venv \
    PATH="/.venv/bin:$PATH"

# uv binary from the official image (pinned to match local uv)
COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /uvx /bin/

# cloud sql proxy binary, so vertex jobs can reach cloud sql (compose uses the proxy container instead)
COPY --from=gcr.io/cloud-sql-connectors/cloud-sql-proxy:2 /cloud-sql-proxy /bin/

# Apply security updates and create a user so we don't run the app as root
RUN set -ex; \
    apt-get update && \
    apt-get upgrade -y && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* && \
    useradd -ms /bin/bash app -d /home/app -u 1000 && \
    mkdir -p /app /.venv && \
    chown app:app /app /.venv

# Switch to the new user
USER app
WORKDIR /app

# Copy dependency files first for better layer caching
COPY --chown=app:app pyproject.toml uv.lock ./

# Extra uv dependency groups, e.g. "--group llm" for the llm-parser image (torch + transformers).
# Empty by default, so the plain ingester image stays small
ARG UV_SYNC_ARGS=""

# Install dependencies in a separate layer (fails if uv.lock is out of date)
RUN --mount=type=cache,target=/home/app/.cache/uv,uid=1000,gid=1000 \
    uv sync --locked --no-dev $UV_SYNC_ARGS

# Copy the rest of the source code
COPY --chown=app:app . ./

# Entry point
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
