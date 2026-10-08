#!/bin/bash
set -e

echo "API container is running!!!"

# Run a custom command if one is given (e.g. `docker compose run api bash`)
if [ $# -gt 0 ]; then
    exec "$@"
fi

# DEV=1 enables auto-reload when code changes (local development)
if [ "${DEV:-0}" = "1" ]; then
    exec uvicorn app:app --host 0.0.0.0 --port 8000 --reload
else
    exec uvicorn app:app --host 0.0.0.0 --port 8000
fi
