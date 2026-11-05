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

# Solo se copian los manifiestos necesarios para instalar dependencias.
COPY uv.lock pyproject.toml README.md ./

# --no-build impide ejecutar scripts de construccion de distribuciones fuente.
# --no-install-project evita construir el proyecto local durante este paso.
RUN uv sync --frozen --no-build --no-install-project \
    && rm -rf /root/.cache/uv

# El codigo y el modelo son de solo lectura para el usuario django.
# S6504: el propietario root impide que el proceso de la API los modifique.
COPY --chown=root:root apps/ ./apps/
COPY --chown=root:root core/ ./core/
COPY --chown=root:root --chmod=644 manage.py ./manage.py
COPY --chown=root:root --chmod=644 modelos/best.pt ./modelos/best.pt
RUN chmod -R go-w /app/apps /app/core \
    && chmod 755 /app/apps /app/core \
    && chmod 644 /app/manage.py /app/modelos/best.pt

# En volúmenes nuevos Docker conserva estos permisos. Los volúmenes ya creados
# como root requieren una migración puntual de propietario en el servidor.
RUN mkdir -p /app/media /app/staticfiles \
    && chown -R django:django /app/media /app/staticfiles

USER django

EXPOSE 8000

CMD ["sh", "-c", "/app/.venv/bin/python manage.py migrate && /app/.venv/bin/python manage.py collectstatic --noinput && exec /app/.venv/bin/gunicorn core.wsgi:application --bind 0.0.0.0:8000 --workers 1 --timeout 120"]
