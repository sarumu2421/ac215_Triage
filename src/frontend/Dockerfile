# frontend image, 4 stages:
#   dev   - the vite dev server w hot reload, for LOCAL development only (docker-compose.yaml builds
#           this stage). never deploy it: the dev server isn't meant for the internet (it was
#           exploited on GKE in Dec 2026 to run a crypto miner)
#   test  - unit + component tests (vitest) w coverage; a failure or coverage under COV_FAIL_UNDER
#           stops the build, same as pytest in the python images
#   build - `vite build` -> static files in dist/ (needs the test stage to have passed)
#   prod  - (default, last stage) nginx serving dist/ as a non-root user. what ci pushes and GKE runs

# ---------- base: node + exact dependencies from the lockfile ----------
FROM node:22-bookworm-slim AS base
# node image already ships a non-root "node" user (uid 1000) - run as that, not root
USER node
WORKDIR /app
COPY --chown=node:node package.json package-lock.json ./
RUN npm ci

# ---------- dev: local development (docker compose) ----------
FROM base AS dev
COPY --chown=node:node . ./
EXPOSE 3000
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]

# ---------- test: vitest + coverage ----------
FROM base AS test
COPY --chown=node:node . ./
# ci.yml passes min_cov; its push job passes SKIP_TESTS=1 because the build job already ran them on
# the same commit
ARG COV_FAIL_UNDER=85
ARG SKIP_TESTS=0
RUN if [ "$SKIP_TESTS" = "1" ]; then echo "tests skipped (SKIP_TESTS=1)"; \
    else COV_FAIL_UNDER=$COV_FAIL_UNDER npm test; fi \
    && touch /tmp/tests-passed

# ---------- build: static production files ----------
FROM base AS build
COPY --chown=node:node . ./
# needs the test stage's marker -> docker can't skip the tests when building prod
COPY --from=test /tmp/tests-passed /tmp/tests-passed
RUN npm run build

# ---------- prod: nginx serves dist/ (no node, no vite) ----------
FROM nginxinc/nginx-unprivileged:1.27-alpine AS prod
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx/default.conf /etc/nginx/conf.d/default.conf
COPY nginx/triage-headers.conf /etc/nginx/triage-headers.conf
COPY nginx/40-triage-config.sh /docker-entrypoint.d/40-triage-config.sh
# the start-up script writes /config.js + the api proxy include as the nginx user (uid 101)
USER root
RUN mkdir -p /etc/nginx/triage \
    && touch /etc/nginx/triage/api-proxy.inc \
    && chown -R 101:101 /etc/nginx/triage /usr/share/nginx/html \
    && chmod 755 /docker-entrypoint.d/40-triage-config.sh
USER 101
EXPOSE 3000
