# Node 22 LTS on Debian bookworm (same base distro as the python services)
FROM node:22-bookworm-slim

# node image already ships a non-root "node" user (uid 1000) - run as that, not root
USER node
WORKDIR /app

# Copy dependency files first for better layer caching
COPY --chown=node:node package.json package-lock.json ./

# Install exact versions from the lockfile (fails if it's out of date)
RUN npm ci

# Copy the rest of the source code
COPY --chown=node:node . ./

# unit + component tests (vitest, src/tests/) w coverage. a failing test or coverage under
# COV_FAIL_UNDER (%) stops the build, same as pytest in the python images. ci.yml passes min_cov;
# its push job passes SKIP_TESTS=1 because the build job already ran them on the same commit
ARG COV_FAIL_UNDER=85
ARG SKIP_TESTS=0
RUN if [ "$SKIP_TESTS" = "1" ]; then echo "tests skipped (SKIP_TESTS=1)"; \
    else COV_FAIL_UNDER=$COV_FAIL_UNDER npm test; fi

EXPOSE 3000

# Entry point
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
