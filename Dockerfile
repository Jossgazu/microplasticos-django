FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

RUN apt-get update && apt-get install -y openssh-client

ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY uv.lock pyproject.toml ./

RUN uv sync --frozen

COPY . /app

CMD [ "uv", "run", "python", "manage.py", "runserver", "0.0.0.0:8000"]