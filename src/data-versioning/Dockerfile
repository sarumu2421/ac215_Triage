# data-versioning container: runs DVC to version the datasets under data/ (trial snapshots,
# eval labels) in the gcs bucket, adapted from the quiz-3 data-versioning tutorial.
# differences from the tutorial: no gcsfuse / --privileged (the tutorial's images start in the
# bucket, ours start on disk - DVC uploads them directly), and the same python/uv template as
# the other containers here
FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1

# same uv setup as the other containers: venv outside /app, since docker-compose mounts the
# whole repo at /app and would hide anything installed there
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/.venv \
    PATH="/.venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /uvx /bin/

# git: DVC needs it to work in the repo (writes .dvc pointer files + .gitignore entries)
RUN set -ex; \
    apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends git && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* && \
    useradd -ms /bin/bash app -d /home/app -u 1000 && \
    mkdir -p /app /.venv && \
    chown app:app /app /.venv

USER app
WORKDIR /app

COPY --chown=app:app pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/home/app/.cache/uv,uid=1000,gid=1000 \
    uv sync --locked --no-dev

# entrypoint lives outside /app because the repo mount replaces /app
COPY --chown=app:app docker-entrypoint.sh /home/app/docker-entrypoint.sh

ENTRYPOINT ["/bin/bash", "/home/app/docker-entrypoint.sh"]
