#!/bin/sh
# Container entrypoint for the single-service deployment (see ../Dockerfile and ../render.yaml).
# Order: open the web port first (so the host sees the service and health checks get an answer), then
# validate configuration, migrate the database with a time limit, then start the API and the worker.
# If any process exits, the container exits so the host restarts it (no half-running service).
set -eu
log() { echo "recoverai-start: $*"; }

# The public origin is the host's own URL unless set explicitly (Render provides RENDER_EXTERNAL_URL).
export ALLOWED_ORIGINS="${ALLOWED_ORIGINS:-${RENDER_EXTERNAL_URL:-}}"

# Hosts may mount a fresh, empty /tmp at start (Render does), so nginx's working folder is created here.
mkdir -p /tmp/nginx
envsubst '${PORT}' < /etc/nginx/templates/recoverai.conf.template > /tmp/nginx/nginx.conf
nginx -c /tmp/nginx/nginx.conf -g 'daemon off;' &
WEB=$!
log "web server listening on port ${PORT} (API not ready yet: /api answers 502 until it is)"

log "checking configuration"
python -m app.config
log "migrating the database (time limit ${MIGRATE_TIMEOUT_SECONDS:-180}s)"
if ! timeout "${MIGRATE_TIMEOUT_SECONDS:-180}" alembic upgrade head; then
    log "database migration failed or timed out: check DATABASE_URL and that the database is reachable"
    kill $WEB 2>/dev/null || true
    exit 1
fi

log "starting API and worker"
uvicorn --factory app.main:app_factory --host 127.0.0.1 --port 8000 --no-access-log --proxy-headers \
    --forwarded-allow-ips 127.0.0.1 &
API=$!
python -m app.worker --interval "${POLL_INTERVAL_SECONDS:-300}" &
WORKER=$!

trap 'kill $API $WORKER $WEB 2>/dev/null' TERM INT
# Exit as soon as any process stops.
while kill -0 $API 2>/dev/null && kill -0 $WORKER 2>/dev/null && kill -0 $WEB 2>/dev/null; do
    sleep 5
done
log "a process stopped; exiting so the host restarts the service"
kill $API $WORKER $WEB 2>/dev/null || true
exit 1
