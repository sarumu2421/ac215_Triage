#!/bin/bash
set -e

echo "Frontend container is running!!!"

# Run a custom command if one is given (e.g. `docker compose run frontend bash`)
if [ $# -gt 0 ]; then
    exec "$@"
fi

# vite dev server w hot reload. forwards /api/... to the api service (API_URL, set by compose)
exec npm run dev
