#!/bin/sh
# Container entrypoint for the single-service deployment (see ../Dockerfile and ../render.yaml).
# 1. Migrate the database (idempotent). 2. Start uvicorn, the worker and nginx.
# If any of the three exits, the container exits so the host restarts it (no half-running service).
set -eu

# The public origin is the host's own URL unless set explicitly (Render provides RENDER_EXTERNAL_URL).
export ALLOWED_ORIGINS="${ALLOWED_ORIGINS:-${RENDER_EXTERNAL_URL:-}}"

# Hosts may mount a fresh, empty /tmp at start (Render does), so nginx's working folder is created here.
mkdir -p /tmp/nginx

python -m app.config            # fail fast with a clear message if configuration is invalid
alembic upgrade head

uvicorn --factory app.main:app_factory --host 127.0.0.1 --port 8000 --no-access-log --proxy-headers \
    --forwarded-allow-ips 127.0.0.1 &
API=$!
python -m app.worker --interval "${POLL_INTERVAL_SECONDS:-300}" &
WORKER=$!
envsubst '${PORT}' < /etc/nginx/templates/recoverai.conf.template > /tmp/nginx/nginx.conf
nginx -c /tmp/nginx/nginx.conf -g 'daemon off;' &
WEB=$!

trap 'kill $API $WORKER $WEB 2>/dev/null' TERM INT
# Exit as soon as any process stops.
while kill -0 $API 2>/dev/null && kill -0 $WORKER 2>/dev/null && kill -0 $WEB 2>/dev/null; do
    sleep 5
done
echo "recoverai: a process stopped; exiting so the host restarts the service" >&2
kill $API $WORKER $WEB 2>/dev/null || true
exit 1
