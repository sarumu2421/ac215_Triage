# 3 stages: base (deps) -> test (runs pytest) -> final image. the final image copies a marker file
# from the test stage, so `docker build` fails if any test fails (same build in ci + on a laptop)

# Use the official Debian-hosted Python image (pinned to bookworm)
FROM python:3.12-slim-bookworm AS base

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

# Install dependencies in a separate layer (fails if uv.lock is out of date)
RUN --mount=type=cache,target=/home/app/.cache/uv,uid=1000,gid=1000 \
    uv sync --locked --no-dev

# ---------- test stage: + dev deps (pytest, pgserver = throwaway postgres), run the tests ----------
FROM base AS test
RUN --mount=type=cache,target=/home/app/.cache/uv,uid=1000,gid=1000 \
    uv sync --locked
COPY --chown=app:app . ./
# db tests build their tables from the schemas in the ingester + patients folders (they read
# /app/tests/../../<folder>/schema.sql = /<folder>/schema.sql). those folders come in as extra
# build contexts: --build-context ingester=src/ingester (ci.yml) / additional_contexts (compose)
COPY --from=ingester schema.sql embeddings_schema.sql /ingester/
COPY --from=patients schema.sql /patients/
# coverage minimum (%): 0 = just print the coverage table. ci passes --build-arg COV_FAIL_UNDER=85
# (not the default: mac builds skip the db tests -> lower coverage than in ci)
ARG COV_FAIL_UNDER=0
# any failed test (or coverage under the minimum) -> the build stops here. passed -> leave a
# marker for the final stage
# SKIP_TESTS=1 only for --platform linux/amd64 builds on a mac (cloud run images): x86 emulation
# crashes pgserver's postgres. the same tests run natively in ci on every push
ARG SKIP_TESTS=0
RUN if [ "$SKIP_TESTS" = "1" ]; then echo "tests skipped (SKIP_TESTS=1)"; \
    else pytest -q --cov=. --cov-report=term --cov-fail-under=$COV_FAIL_UNDER; fi \
    && touch /tmp/tests-passed

# ---------- final image: no test deps ----------
FROM base
# needs the test stage's marker -> docker can't skip the test stage
COPY --from=test /tmp/tests-passed /tmp/tests-passed

# Copy the rest of the source code
COPY --chown=app:app . ./

EXPOSE 8000

# Entry point
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
