# syntax=docker/dockerfile:1
# -----------------------------------------------------------------------------
# Stage 1: Build Go High-Throughput Streaming Gateway
# -----------------------------------------------------------------------------
FROM golang:1.22-bookworm AS gateway-builder

WORKDIR /build

COPY go.mod ./
COPY main.go ./
COPY app/static ./app/static

RUN CGO_ENABLED=0 GOOS=linux go build -ldflags="-s -w" -o prism-gateway .

# -----------------------------------------------------------------------------
# Stage 2: Runtime Container with Python 3.12 Engine & Prism Gateway
# -----------------------------------------------------------------------------
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PRISM_HOST=0.0.0.0 \
    PRISM_PORT=8000 \
    PRISM_WORKER_PORT=8001 \
    PRISM_MAX_CONCURRENT_JOBS=8 \
    PRISM_ALLOWED_ORIGINS="http://127.0.0.1:8000,http://localhost:8000" \
    PRISM_ALLOWED_HOSTS="127.0.0.1,localhost,0.0.0.0"

WORKDIR /app

# Install system dependencies (curl for healthchecks, fonts for rendering)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install Python requirements
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy compiled Go gateway
COPY --from=gateway-builder /build/prism-gateway /usr/local/bin/prism-gateway

# Copy application source & desktop launcher
COPY app ./app
COPY desktop.py ./

# Expose primary application port
EXPOSE 8000

# Health check probe
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://127.0.0.1:8000/health || exit 1

# Start the unified streaming gateway
CMD ["/usr/local/bin/prism-gateway"]
