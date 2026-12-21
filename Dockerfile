# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
# The key here is only for this one command and is not used by the running server.
RUN SECRET_KEY=build-only ENCRYPTION_KEY= python manage.py collectstatic --noinput

RUN useradd --system --uid 10001 --create-home app
USER app
EXPOSE 8000

# The database tables are brought up to date on every start.
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers ${GUNICORN_WORKERS:-2} --threads 8 --timeout 60 --worker-tmp-dir /dev/shm --access-logfile - --error-logfile -"]
