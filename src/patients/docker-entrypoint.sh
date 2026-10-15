#!/bin/bash
set -e

echo "Patient loader container is running!!!"

# Run a custom command if one is given (e.g. `docker compose run patients bash`)
if [ $# -gt 0 ]; then
    exec "$@"
fi

exec python load_patients.py
