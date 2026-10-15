#!/bin/bash
# open a shell in the frontend container, w the dev server port published
# (run `npm run dev` inside to start it)
set -e
cd "$(dirname "$0")/../.."
docker compose run --rm --service-ports frontend bash
