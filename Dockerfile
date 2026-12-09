# syntax=docker/dockerfile:1
# Stage 1: build the web client
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: API server, serving the built client
FROM python:3.12-slim
ARG BUILD_SHA=docker
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SQLTUTOR_STATIC_DIR=/app/frontend/dist \
    SQLTUTOR_DATABASE_URL=sqlite:////data/sqltutor.db \
    SQLTUTOR_BUILD=${BUILD_SHA} \
    SQLTUTOR_WORKERS=4
WORKDIR /app
COPY backend/pyproject.toml backend/
COPY backend/sqltutor backend/sqltutor
RUN pip install --no-cache-dir ./backend
COPY --from=web /web/dist /app/frontend/dist
RUN useradd --system --uid 10001 tutor && mkdir -p /data && chown tutor /data
USER tutor
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=25s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health', timeout=4)"
# Multi-worker Uvicorn (default 4 workers) for parallel classroom load (60+ concurrent students).
# Set SQLTUTOR_WORKERS=1 only if learners connect personal Oracle databases (SQLTUTOR_ALLOW_LEARNER_ORACLE=true).
CMD ["sh", "-c", "exec uvicorn sqltutor.api.main:app --host 0.0.0.0 --port 8000 --workers ${SQLTUTOR_WORKERS:-4} --proxy-headers --forwarded-allow-ips='*' --timeout-keep-alive 30"]
