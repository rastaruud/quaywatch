# --- stage 1: build the web interface (React + TypeScript + Vite + Tailwind). Node is only needed here, not at runtime.
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json ./
RUN npm install --no-audit --no-fund
COPY web/ ./
RUN npm run build

# --- stage 2: the app
FROM python:3.13-slim
LABEL org.opencontainers.image.source="https://github.com/rastaruud/quaywatch" \
      org.opencontainers.image.description="Quaywatch - monitoring for Docker, hosts and services" \
      org.opencontainers.image.licenses="Unlicense"
RUN apt-get update && apt-get install -y --no-install-recommends iputils-ping tzdata openssh-client openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY VERSION ./VERSION
COPY app ./app
COPY static ./static
COPY --from=web /web/dist ./web/dist
COPY agent ./agent
COPY deploy ./deploy
COPY docs ./docs
COPY tools ./tools
ENV DOCKMON_DB=/data/quaywatch.db
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/api/health')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
