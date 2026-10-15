#!/bin/bash
set -e

echo "Frontend container is running!!!"

# Run a custom command if one is given (e.g. `docker compose run frontend bash`)
if [ $# -gt 0 ]; then
    exec "$@"
fi

# vite dev server w hot reload. reads synthetic patients from /patients (mounted by compose)
exec npm run dev
