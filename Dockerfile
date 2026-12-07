FROM python:3.11-slim

ARG APP_GIT_COMMIT=""
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    APP_GIT_COMMIT=${APP_GIT_COMMIT}

LABEL org.opencontainers.image.title="BioControl ZKTeco SenseFace 2A" \
      org.opencontainers.image.source="https://github.com/wisenderNet/biopro"

WORKDIR /app

# Dependencias del sistema (cliente PostgreSQL 16 para pg_dump/pg_restore, zona horaria Ecuador y red)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev curl ca-certificates gnupg tzdata iputils-ping \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] http://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 \
    && ln -fs /usr/share/zoneinfo/America/Guayaquil /etc/localtime \
    && dpkg-reconfigure -f noninteractive tzdata \
    && apt-get purge -y gnupg && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY . /app/
RUN mkdir -p /app/data/backups

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fs http://127.0.0.1:8000/api/system/version || exit 1

# Los datos de demostración solo se cargan si SEED_DEMO_DATA=true
CMD ["sh", "-c", "python scripts/init_db.py && if [ \"${SEED_DEMO_DATA:-false}\" = \"true\" ]; then python scripts/seed_demo_data.py; fi && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
