# workflow image: the "control desk" we run cli.py from to compile + submit vertex ai pipelines.
# it never runs on vertex itself - the pipeline steps run the ingester-train image (see cli.py).
# same as the class's src/workflow/Dockerfile, minus the gcloud cli (cli.py doesn't use it,
# it authenticates w the service account key) so the image stays small
FROM python:3.12-slim-bookworm

# Prevent apt from showing prompts
ENV DEBIAN_FRONTEND=noninteractive

# Python wants UTF-8 locale
ENV LANG=C.UTF-8

# Tell Python to disable buffering so we don't lose any logs
ENV PYTHONUNBUFFERED=1

# uv settings: copy packages instead of hardlinking, and keep the venv outside /app so the
# docker-shell.sh code mount doesn't hide it
ENV UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/.venv \
    PATH="/.venv/bin:$PATH"

# uv binary from the official image (same version as the ingester image)
COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /uvx /bin/

# Create a user so we don't run as root
RUN useradd -ms /bin/bash app -d /home/app -u 1000 && \
    mkdir -p /app /.venv && \
    chown app:app /app /.venv

USER app
WORKDIR /app

# Copy dependency files first for better layer caching
COPY --chown=app:app pyproject.toml uv.lock ./

# Install dependencies in a separate layer (fails if uv.lock is out of date)
RUN uv sync --locked --no-dev

# Copy the rest of the source code
COPY --chown=app:app . ./

# Entry point
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
