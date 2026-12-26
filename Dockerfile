# Single-container image for hosts that give one web service (Render free plan).
# Same code as docker-compose: nginx serves the UI and proxies /api to uvicorn; the worker runs alongside.
# Local development keeps using docker-compose.yml (separate api, worker, web and db containers).

FROM node:24-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx gettext-base \
    && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/nginx/sites-enabled/default
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt
COPY backend/ ./
COPY --from=web /web/dist /srv/web
COPY deploy/nginx.conf.template /etc/nginx/templates/recoverai.conf.template
COPY deploy/start.sh /usr/local/bin/recoverai-start
RUN chmod +x /usr/local/bin/recoverai-start \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /tmp/nginx \
    && chown -R app /app /tmp/nginx /etc/nginx/conf.d /var/lib/nginx /var/log/nginx
USER app
ENV PORT=10000
EXPOSE 10000
CMD ["recoverai-start"]
