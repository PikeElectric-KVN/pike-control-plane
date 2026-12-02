FROM python:3.11-slim AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock* ./

# Install production dependencies — no-dev, no-frozen so new deps in pyproject.toml
# are picked up even if uv.lock hasn't been regenerated locally yet.
RUN uv sync --no-dev --no-install-project

# ---- Runtime stage ----
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Shared libraries needed at runtime:
#   libpq5        - PostgreSQL client (asyncpg/psycopg2)
#   libglib2.0-0  - opencv-python-headless (cv2); the headless build needs no X/GL libs
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Microsoft ODBC Driver 18 for SQL Server + unixODBC — what `pyodbc` needs to
# reach SQL Server from workflow Python / tool steps (pymssql and python-tds
# need nothing extra). The repo is fetched over HTTPS; behind a TLS-inspecting
# proxy pass its CA as the optional `extra_ca` build secret (docker-compose.dev.yml
# does). It is trusted only for this step and removed again, never baked in.
RUN --mount=type=secret,id=extra_ca,required=false \
    set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl; \
    if [ -s /run/secrets/extra_ca ]; then \
        cp /run/secrets/extra_ca /usr/local/share/ca-certificates/extra-ca.crt; \
        update-ca-certificates; \
    fi; \
    . /etc/os-release; \
    # Microsoft's setup package installs the repo entry AND the signing key the
    # repo for this Debian release is signed with (Debian 13's is newer than
    # the long-standing microsoft.asc, which apt then rejects as unsigned).
    curl -fsSL -o /tmp/packages-microsoft-prod.deb \
        "https://packages.microsoft.com/config/debian/${VERSION_ID}/packages-microsoft-prod.deb"; \
    dpkg -i /tmp/packages-microsoft-prod.deb; \
    rm /tmp/packages-microsoft-prod.deb; \
    apt-get update; \
    ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 unixodbc; \
    apt-get purge -y --auto-remove curl; \
    if [ -f /usr/local/share/ca-certificates/extra-ca.crt ]; then \
        rm /usr/local/share/ca-certificates/extra-ca.crt; \
        update-ca-certificates --fresh; \
    fi; \
    rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY --from=builder /app/.venv /app/.venv

COPY pyproject.toml uv.lock* ./
COPY alembic.ini ./
COPY alembic/ ./alembic/
# Second Alembic history, for the data plane. Needed even though the CMD below
# only runs the control one: `_run_data_plane_migrations` in app/main.py brings
# every configured shard to head on boot. It skips the shard that IS the control
# database, so a single-database deployment never reads these files — but the
# first DB_SHARD_DSNS entry would fail every replica's boot without them.
COPY alembic_data.ini ./
COPY alembic_data/ ./alembic_data/
COPY app/ ./app/

# Install the project package itself into the existing venv
RUN uv sync --no-dev

EXPOSE 8000

# Wait for postgres, run migrations, then start the ASGI server.
# The wait loop extracts host/port from DATABASE_URL and retries for up to 60s.
CMD ["sh", "-c", "\
  DB_HOST=$(python -c \"import os,re; m=re.search(r'@([^:/]+)', os.environ.get('DATABASE_URL','')); print(m.group(1) if m else '')\") && \
  DB_PORT=$(python -c \"import os,re; m=re.search(r'@[^:]+:(\\d+)', os.environ.get('DATABASE_URL','')); print(m.group(1) if m else '5432')\") && \
  echo \"Waiting for postgres at $DB_HOST:$DB_PORT...\" && \
  for i in $(seq 1 30); do \
    python -c \"import socket; s=socket.create_connection(('$DB_HOST', int('$DB_PORT')), timeout=2); s.close()\" 2>/dev/null && break; \
    echo \"Attempt $i/30 — postgres not ready, retrying in 2s...\"; \
    sleep 2; \
  done && \
  alembic upgrade head && \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2"]
