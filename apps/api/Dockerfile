# ShotStudio API image: FastAPI + alembic migrations + ffmpeg (stitch/mix).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# ffmpeg/ffprobe are required by editing_service (stitch, audio mix) and the
# stock footage provider.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies first so source changes don't bust the pip layer cache.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini ./
COPY migrations ./migrations
COPY shotstudio_api ./shotstudio_api

# Run as non-root; /app/media is the durable artifact store (named volume in
# compose — the volume inherits this ownership on first mount).
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/media \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Apply migrations, then serve. DATABASE_URL must point at the postgres service.
CMD ["sh", "-c", "alembic upgrade head && uvicorn shotstudio_api.main:app --host 0.0.0.0 --port 8000"]
