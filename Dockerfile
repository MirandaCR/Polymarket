FROM python:3.11-slim

# Non-root user for security
RUN useradd -m -u 1000 mirofish

WORKDIR /app

# System deps for web3/cryptography
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ libssl-dev curl \
    && rm -rf /var/lib/apt/lists/*

# Python deps first (cacheable layer)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Application code
COPY src/ ./src/
COPY main.py .
COPY .env.example .

# Data + logs directories (mounted as volumes in production)
RUN mkdir -p data logs && chown -R mirofish:mirofish /app

USER mirofish

EXPOSE 8888

HEALTHCHECK --interval=10s --timeout=5s --start-period=30s \
    CMD curl -f http://localhost:8888/health || exit 1

CMD ["python", "main.py", "--mode", "paper", "--port", "8888"]
