# Build from the KEEN repository root, so the image can carry config/:
# docker build -f services/api/Dockerfile -t keen-api .
# Pinned by digest; tools/docker_image_pins.py keeps the digest current.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    curl \
    python3-poetry \
    python3-venv \
    poppler-utils \
  && rm -rf /var/lib/apt/lists/*

COPY services/api/pyproject.toml services/api/poetry.lock* /app/

# Make poetry put the venv in /app/.venv and use the image's Python
RUN poetry config virtualenvs.in-project true \
 && poetry env use /usr/local/bin/python \
 && if [ -f poetry.lock ]; then \
      poetry install --only main --no-interaction --no-ansi --no-root; \
    else \
      poetry lock --no-interaction --no-ansi \
   && poetry install --only main --no-interaction --no-ansi --no-root; \
    fi

# Make the venv the default Python for runtime
ENV PATH="/app/.venv/bin:$PATH"

# App source
COPY services/api/app /app/app
COPY services/api/alembic.ini /app/alembic.ini
COPY services/api/alembic /app/alembic
COPY services/api/scripts /app/scripts

EXPOSE 8080

RUN chmod +x /app/scripts/start.sh

# create non-root user
RUN addgroup --system --gid 10001 keen \
 && adduser  --system --uid 10001 --ingroup keen --home /home/keen keen \
 && mkdir -p /var/lib/keen /app/data/artifacts \
 && chown -R keen:keen /app /var/lib/keen

# The shipped source and mapping configuration. Keen reads a document from
# PostgreSQL once one is stored there, and from these files until then. The
# first migration stores the rules and the main sources' inputs, and the web
# interface stores the rest as administrators edit them. Its files stay owned
# by root. An installation can mount its own files over it (see README.md).
COPY config /app/config

USER keen
ENV HOME=/home/keen

CMD ["/app/scripts/start.sh"]
