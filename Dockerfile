FROM python:3.11-slim-bookworm

# Install ffmpeg, ffprobe and build utilities
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user (UID 10001) and isolation directories
RUN useradd -u 10001 -m -s /bin/bash appuser && \
    mkdir -p /app /data/output /data/work /data/backgrounds /data/db /data/input /models /run/secrets /tmp && \
    chown -R appuser:appuser /app /data /models /run/secrets /tmp

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source code and default configuration
COPY --chown=appuser:appuser src/ ./src/
COPY --chown=appuser:appuser config.yaml .

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    HF_HOME=/models \
    TMPDIR=/tmp

USER appuser

CMD ["python", "-m", "src.worker"]
