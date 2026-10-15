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

EXPOSE 3000

# Entry point
ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
