#!/bin/bash
# runs every time the container starts (like the tutorial's docker-entrypoint.sh)
set -e

echo "Container is running!!!"
echo "DVC version: $(dvc --version)"

# the repo is mounted from the host, so its files belong to a different user than this
# container's - tell git (and DVC, which uses git) that's fine
git config --global --add safe.directory /app

# DVC logs into gcs w google's default credentials: the service-account key if
# GOOGLE_APPLICATION_CREDENTIALS points at one (secrets/), otherwise your own
# `gcloud auth application-default login`, mounted read-only from ~/.config/gcloud
if [ -n "$GOOGLE_APPLICATION_CREDENTIALS" ] && [ -f "$GOOGLE_APPLICATION_CREDENTIALS" ]; then
    echo "gcp login: service-account key $GOOGLE_APPLICATION_CREDENTIALS"
elif [ -f "$HOME/.config/gcloud/application_default_credentials.json" ]; then
    unset GOOGLE_APPLICATION_CREDENTIALS
    echo "gcp login: your gcloud application-default login"
else
    echo "WARNING: no gcp login found - add a key to secrets/ or run 'gcloud auth application-default login' on your machine"
fi

# run a given command (e.g. `docker compose run --rm data-versioning dvc status`),
# otherwise keep a shell open like the tutorial
if [ $# -gt 0 ]; then
    exec "$@"
fi
exec /bin/bash
