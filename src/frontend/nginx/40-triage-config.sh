#!/bin/sh
# runs at container start (nginx image: /docker-entrypoint.d/), before nginx starts:
#  1. /config.js: the runtime settings the app reads (src/firebase.js) from env vars - so one image
#     works everywhere (local, ci, gke) and the firebase web config isn't baked into the build
#  2. the /api/ proxy, only if API_URL is set (local compose + ci; GKE's edge routes /api itself)
set -eu

# a JSON string w backslashes + double quotes escaped
js() { printf '%s' "${1:-}" | sed 's/\\/\\\\/g; s/"/\\"/g'; }

cat > /usr/share/nginx/html/config.js <<EOF
window.__TRIAGE_CONFIG__ = {
  "VITE_FIREBASE_API_KEY": "$(js "${VITE_FIREBASE_API_KEY:-}")",
  "VITE_FIREBASE_AUTH_DOMAIN": "$(js "${VITE_FIREBASE_AUTH_DOMAIN:-}")",
  "VITE_FIREBASE_PROJECT_ID": "$(js "${VITE_FIREBASE_PROJECT_ID:-}")",
  "VITE_AUTH_DISABLED": "$(js "${VITE_AUTH_DISABLED:-0}")"
};
EOF

if [ -n "${API_URL:-}" ]; then
  # like vite's dev proxy: /api/x -> $API_URL/x, w the api's own Host header (nginx's default).
  # long timeout: a match takes 60-90 s
  cat > /etc/nginx/triage/api-proxy.inc <<EOF
location /api/ {
    proxy_pass ${API_URL%/}/;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;
    client_max_body_size 5m;
}
EOF
else
  : > /etc/nginx/triage/api-proxy.inc
fi
