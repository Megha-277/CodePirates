FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VETO_DB_PATH=/var/data/veto.db \
    VETO_EVIDENCE_DIR=/var/data/evidence \
    VETO_EXPORTS_DIR=/var/data/exports \
    VETO_HEADLESS=true

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Install backend dependencies and Chromium
COPY backend/requirements.txt /app/backend/requirements.txt

RUN pip install --no-cache-dir -r backend/requirements.txt \
    && python -m playwright install --with-deps chromium

# Copy backend and mock websites
COPY backend/ /app/backend/
COPY sites/ /app/sites/

RUN mkdir -p /var/data/evidence /var/data/exports

EXPOSE 8000

CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
