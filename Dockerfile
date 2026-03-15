FROM python:3.12-slim

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Copy README.md (required by pyproject.toml) and dependency files
COPY README.md pyproject.toml uv.lock ./

# Copy timetree_exporter module (required by uv sync)
COPY timetree_exporter/ ./timetree_exporter/

# Install uv package manager
RUN pip install --no-cache-dir uv

# Install existing dependencies from pyproject.toml
RUN uv sync --frozen --no-dev

# Install additional web server dependencies
RUN uv pip install --no-cache-dir \
    "fastapi>=0.115.0,<1.0.0" \
    "uvicorn[standard]>=0.32.0,<1.0.0" \
    "python-multipart>=0.0.9,<1.0.0" \
    "portalocker>=2.10.0,<3.0.0"

# Copy application code
COPY timetree_exporter/ ./timetree_exporter/
COPY server/ ./server/

# Create cache directory with proper permissions
RUN mkdir -p /tmp/timetree_cache && \
    chmod 777 /tmp/timetree_cache

# Expose port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8080/health || exit 1

# Set environment variables
ENV PYTHONUNBUFFERED=1
ENV TIMETREE_CACHE_DIR=/tmp/timetree_cache

# Run the application
CMD ["uv", "run", "--no-dev", "uvicorn", "server.main:app", "--host", "0.0.0.0", "--port", "8080"]
