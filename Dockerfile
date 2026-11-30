FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 FLASK_APP=balseva:create_app
# postgresql-client provides pg_dump / pg_restore for `flask backup` / `flask restore`
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --create-home --uid 1000 app && mkdir -p /app/uploads /app/backups /app/instance && chown -R app /app
USER app
EXPOSE 8000
CMD ["sh", "-c", "flask db upgrade && gunicorn -w 3 -b 0.0.0.0:8000 --access-logfile - wsgi:app"]
