# Pike Workflow Runtime — standalone container.
#
# Talks to the backend API over httpx (no direct DB access) and executes tool /
# workflow-Python code locally with the shared DB-free executor.
#
# It installs the BACKEND's full dependency set so the runtime has library
# parity with the backend: anything tool/Python-step code can import in-process
# (cv2, numpy, fpdf2, pillow, openpyxl, pypdf, requests, …) is importable here
# too — no library limitations on the runtime.

FROM python:3.12-slim

WORKDIR /app

# System libs needed by opencv-python-headless (cv2) at runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 \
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

RUN pip install --no-cache-dir uv

# Install the same dependencies the backend declares, so user code that runs on
# "Auto" (in the backend) behaves identically when offloaded to this runtime.
# `requests` is added on top since tool code commonly imports it.
COPY backend/pyproject.toml ./pyproject.toml
RUN uv pip install --system -r pyproject.toml requests

COPY backend/app/runtime_package/main.py ./main.py
# Single source of truth for how tool / Python-step code is exec'd, shared with
# the backend.
COPY backend/app/services/tool_executor.py ./tool_executor.py
# The executor imports the sandbox's frozen-clock datetime as
# `app.core.sandbox_datetime`; ship it at that path (a namespace package — no
# __init__ needed) or the runtime dies on startup with "No module named 'app'".
COPY backend/app/core/sandbox_datetime.py ./app/core/sandbox_datetime.py

ENV PYTHONUNBUFFERED=1

# Required at runtime (injected via env / Key Vault / secrets):
#   PIKE_API_URL       — e.g. https://pike-prod-backend.azurecontainerapps.io/api/v1
#   PIKE_RUNTIME_KEY   — pk_rt_... (from the Runtimes admin page)

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import httpx" || exit 1

CMD ["python", "main.py"]
