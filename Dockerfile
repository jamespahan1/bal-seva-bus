FROM python:3.12-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FLASK_APP=balseva:create_app
# pg_dump / pg_restore for `flask backup` / `flask restore`. The client must match the server's major
# version (PostgreSQL 16): Debian's own postgresql-client is 17, whose dumps a 16 server cannot restore.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt trixie-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 \
    && apt-get purge -y curl && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
ENV PATH="/usr/lib/postgresql/16/bin:${PATH}"
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --create-home --uid 1000 app && mkdir -p /app/uploads /app/backups /app/instance && chown -R app /app
USER app
EXPOSE 8000
# Sized for 1 vCPU / 2 GB: 2 processes x 4 threads. Override with GUNICORN_CMD_ARGS in .env if needed.
ENV GUNICORN_CMD_ARGS="--workers 2 --threads 4 --worker-class gthread --timeout 120 --graceful-timeout 30 --max-requests 1000 --max-requests-jitter 100 --access-logfile -"
CMD ["sh", "-c", "flask db upgrade && flask seed-defaults && exec gunicorn -b 0.0.0.0:8000 wsgi:app"]
