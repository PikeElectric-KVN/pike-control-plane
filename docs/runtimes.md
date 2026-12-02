# Runtimes

A runtime is a worker that runs workflow Python steps and tool code **on its own network**. For
example, a Windows server inside the company network can reach an on-prem SQL Server that the cloud
backend can't. It only needs **outbound HTTPS** to the environment's backend; nothing calls in to it.

Workflow orchestration stays on the backend. The runtime claims jobs routed to it, runs the step code
locally with the same executor the backend uses (`tool_executor.py`), and reports results back.

## Install on a Windows server: one command

1. In Pike, go to **Org → Runtimes**, then **New runtime** (or **Rotate key** on an existing one).
2. In the dialog, **Install on Windows** shows a command with this environment's backend address and
   the new key filled in:
   ```powershell
   irm 'https://<backend>/api/v1/runtime/install.ps1' | iex; Install-PikeRuntime -Key 'pk_rt_…'
   ```
3. On the server, open **PowerShell as administrator** and paste it.

The installer then:
- installs Python 3.12 with `winget` if no Python 3.11+ is present;
- downloads the runtime package from the backend, so it always matches that backend's version;
- creates `C:\PikeRuntime\.venv` and installs `requirements.txt` (the runtime and the libraries step
  code can import, not the backend's server stack);
- writes `C:\PikeRuntime\.env` (`PIKE_API_URL`, `PIKE_RUNTIME_KEY`), readable only by administrators,
  SYSTEM and the runtime's account;
- registers a scheduled task, **PikeRuntime**, which starts at boot and runs `run.cmd`. That script
  restarts the runtime 10 s after it exits;
- starts it and waits until it reports in. It then shows **Online** on the Runtimes page.

**Upgrade and uninstall.** **Server commands** on each runtime card (Org → Runtimes) gives these
commands ready to copy. None of them contains the key, because the server already has it:

```powershell
irm 'https://<backend>/api/v1/runtime/install.ps1' | iex; Install-PikeRuntime                  # upgrade (reuses the saved key)
irm 'https://<backend>/api/v1/runtime/install.ps1' | iex; Uninstall-PikeRuntime                # stop + remove the task, keep files
irm 'https://<backend>/api/v1/runtime/install.ps1' | iex; Uninstall-PikeRuntime -RemoveFiles   # …and delete C:\PikeRuntime
```

Deleting a runtime in Pike doesn't stop the server, so the Delete dialog shows the uninstall command
too.

**Options** for `Install-PikeRuntime`:

| Option | Default | |
| --- | --- | --- |
| `-Key` | the saved key | Required on a first install; omit it to reuse the key in `.env` |
| `-InstallDir` | `C:\PikeRuntime` | Where the runtime is installed |
| `-TaskName` | `PikeRuntime` | Name of the scheduled task |
| `-RunAsSystem` | off | Run as SYSTEM instead of NETWORK SERVICE |
| `-ApiUrl` | this backend | Another backend's API address |

**Notes**
- **Account:** by default the runtime runs as **NETWORK SERVICE**, which is low-privilege. On the
  network it acts as the computer account, which is the identity SQL Server sees with Windows
  authentication.
- **SQL Server through `pyodbc`:** install Microsoft's *ODBC Driver 18 for SQL Server* on the server.
  `pymssql` and `python-tds` need nothing extra.
- **Logs:** `C:\PikeRuntime\logs\runtime.log`.
- **Proxy and TLS inspection:** add `HTTPS_PROXY=…` and/or `SSL_CERT_FILE=…` lines to `.env`.
- **The key:** the install command contains it, so treat the command like a password. Rotating the
  key in Pike makes the old one stop working; re-run the new command to update the server.

## Sending workflows to a runtime

- **Per workflow:** pick the runtime in the workflow builder.
- **Org-wide:** mark it **Default** on the Runtimes page. Every workflow in the org without its own
  choice then runs there, and if the runtime is down those jobs wait in the queue.

## What the package contains

The backend builds it from its own files (`backend/app/services/runtime_package.py`) and serves it at
`GET /api/v1/runtime/package.zip`. Downloading it requires the runtime key.

```
main.py                       the runtime              (backend/app/runtime_package/main.py)
run.cmd                       keeps it running         (backend/app/runtime_package/run.cmd)
requirements.txt              its libraries            (backend/app/runtime_package/requirements.txt)
tool_executor.py              how step code runs       (backend/app/services/tool_executor.py)
app/core/sandbox_datetime.py  the executor's clock     (backend/app/core/sandbox_datetime.py)
```

The installer itself is served at `GET /api/v1/runtime/install.ps1`. It's public because it holds no
secret. The Docker runtime image (`runtime/Dockerfile`) copies the same files.
