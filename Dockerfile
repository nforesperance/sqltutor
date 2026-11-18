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
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    SQLTUTOR_STATIC_DIR=/app/frontend/dist \
    SQLTUTOR_DATABASE_URL=sqlite:////data/sqltutor.db
WORKDIR /app
COPY backend/pyproject.toml backend/
COPY backend/sqltutor backend/sqltutor
RUN pip install --no-cache-dir ./backend
COPY --from=web /web/dist /app/frontend/dist
RUN useradd --system --uid 10001 tutor && mkdir -p /data && chown tutor /data
USER tutor
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health', timeout=4)"
# One worker on purpose: personal Oracle connections and the expected-result
# cache live in process memory. Requests are served concurrently by the thread pool.
CMD ["uvicorn", "sqltutor.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
