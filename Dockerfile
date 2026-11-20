FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        openssh-client \
        libgl1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system django \
    && useradd --system --gid django --create-home --home-dir /home/django django

ENV PYTHONUNBUFFERED=1 \
    UV_PYTHON=/usr/local/bin/python3 \
    UV_LINK_MODE=copy

WORKDIR /app

# El código no se instala como paquete: solo dependencias bloqueadas.
COPY uv.lock pyproject.toml README.md ./

RUN uv sync --frozen --no-build --no-install-project \
    && rm -rf /root/.cache/uv

# Evita COPY .: no arrastrar claves, historial Git, datasets privados ni .env.
# El proceso web no puede modificar su código o los pesos del modelo.
COPY --chown=root:root apps/ ./apps/
COPY --chown=root:root core/ ./core/
COPY --chown=root:root --chmod=644 manage.py ./manage.py
COPY --chown=root:root --chmod=644 modelos/best.pt modelos/bestboxes.pt ./modelos/
RUN chmod -R go-w /app/apps /app/core \
    && chmod 755 /app/modelos \
    && chmod 644 /app/modelos/best.pt /app/modelos/bestboxes.pt \
    && mkdir -p /app/media /app/staticfiles \
    && chown -R django:django /app/media /app/staticfiles

USER django

EXPOSE 8000

CMD ["sh", "-c", "/app/.venv/bin/python manage.py migrate && /app/.venv/bin/python manage.py collectstatic --noinput && exec /app/.venv/bin/gunicorn core.wsgi:application --bind 0.0.0.0:8000 --workers 1 --timeout 120"]
