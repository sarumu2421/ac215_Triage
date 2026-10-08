#!/bin/bash
set -e

echo "Ingester container is running!!!"

# Run a custom command if one is given (e.g. `docker compose run ingester bash`)
if [ $# -gt 0 ]; then
    exec "$@"
fi

exec python main.py

