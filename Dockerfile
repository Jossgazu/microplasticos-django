FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        openssh-client \
        libgl1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    UV_PYTHON=/usr/local/bin/python3

WORKDIR /app

COPY uv.lock pyproject.toml ./

RUN uv sync --frozen

COPY . /app

EXPOSE 8000

CMD ["sh", "-c", "uv run --frozen --no-sync python manage.py migrate && uv run --frozen --no-sync python manage.py collectstatic --noinput && exec uv run --frozen --no-sync gunicorn core.wsgi:application --bind 0.0.0.0:8000 --workers 1 --timeout 120"]
# CMD ["sh", "-c", "uv run --frozen --no-sync python manage.py migrate && uv run --frozen --no-sync python manage.py collectstatic --noinput && exec uv run --frozen --no-sync gunicorn core.wsgi:application --bind 0.0.0.0:8000 --workers 1 --timeout 120"]