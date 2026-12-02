<#
.SYNOPSIS
  KBase QA runner — executes the qa/automation/* suites and writes results to qa/results/latest/.

.PARAMETER Phase
  Which phase to run: deps, services, backend, e2e, security, performance, summarize, all (default).

.PARAMETER SkipServices
  Skip the docker-compose Postgres + migration phase. Useful for re-runs.

.EXAMPLE
  ./qa/run.ps1
  ./qa/run.ps1 -Phase backend
  ./qa/run.ps1 -Phase e2e -SkipServices
#>
[CmdletBinding()]
param(
  [ValidateSet('deps','services','backend','e2e','security','performance','summarize','all')]
  [string]$Phase = 'all',
  [switch]$SkipServices
)

$ErrorActionPreference = 'Continue'
$RepoRoot   = Split-Path -Parent $PSScriptRoot
$QaRoot     = $PSScriptRoot
$ResultsDir = Join-Path $QaRoot 'results\latest'
$BackendDir = Join-Path $RepoRoot 'backend'
$FrontendDir = Join-Path $RepoRoot 'frontend'

# Mutable phase status table — summarize phase reads this.
$Script:PhaseStatus = [ordered]@{}

function Write-Header($name) { Write-Host ""; Write-Host "── $name ──" -ForegroundColor Cyan }

function Ensure-Dir($p) {
  if (-not (Test-Path $p)) { New-Item -ItemType Directory -Path $p -Force | Out-Null }
}

function Set-Phase($name, $exitCode) {
  $Script:PhaseStatus[$name] = $exitCode
  if ($exitCode -eq 0) { Write-Host "[$name] OK" -ForegroundColor Green }
  else                 { Write-Host "[$name] FAILED (exit $exitCode)" -ForegroundColor Yellow }
}

function Resolve-QaPython {
  <#
    One interpreter for every QA-owned python step — the deps install, locust,
    and summarize.py. Resolved explicitly instead of trusting PATH because the
    backend's own .venv is usually active in the shell this gets run from, and
    it sits ahead of the real interpreter while containing neither pip nor
    locust. The symptom is a phase that fails with "No module named locust"
    even though locust is installed, which reads as a missing dependency rather
    than as the wrong python. Set QA_PYTHON to override.

    The backend's own steps are unaffected: they go through
    `uv run --project backend`, which picks its interpreter itself.
  #>
  $candidates = @()
  if ($env:QA_PYTHON) { $candidates += $env:QA_PYTHON }
  $candidates += (Get-Command python -All -ErrorAction SilentlyContinue | ForEach-Object { $_.Source })
  foreach ($c in $candidates) {
    if (-not $c) { continue }
    # Any in-repo virtualenv is the wrong answer here by construction.
    if ($c -like (Join-Path $RepoRoot '*\.venv\*')) { continue }
    & $c -c 'import pip' *> $null
    if ($LASTEXITCODE -eq 0) { return $c }
  }
  Write-Host 'No python with pip outside the repo venvs — falling back to PATH' -ForegroundColor Yellow
  return 'python'
}
$QaPython = Resolve-QaPython

function Phase-Deps {
  Write-Header 'deps'
  Push-Location $BackendDir
  try {
    & uv sync --group dev
    Set-Phase 'deps-backend' $LASTEXITCODE
  } finally { Pop-Location }

  & $QaPython -m pip install -r (Join-Path $QaRoot 'requirements.txt') --quiet
  Set-Phase 'deps-python' $LASTEXITCODE

  Push-Location $FrontendDir
  try {
    if (Test-Path 'node_modules\@playwright\test') { Write-Host 'frontend deps present — skipping npm ci' }
    else { & npm ci }
    & npx playwright install --with-deps chromium
    Set-Phase 'deps-frontend' $LASTEXITCODE
  } finally { Pop-Location }

  $E2EDir = Join-Path $QaRoot 'automation\e2e'
  Push-Location $E2EDir
  try {
    if (Test-Path 'node_modules\@playwright\test') { Write-Host 'qa e2e deps present — skipping npm install' }
    else { & npm install }
    & npx playwright install --with-deps chromium
    Set-Phase 'deps-e2e' $LASTEXITCODE
  } finally { Pop-Location }
}

function Phase-Services {
  Write-Header 'services'
  if ($SkipServices) { Write-Host 'Skipping services per -SkipServices'; return }
  Push-Location $RepoRoot
  try {
    & docker compose up -d postgres
    # Wait for Postgres health
    $deadline = (Get-Date).AddSeconds(60)
    do {
      Start-Sleep -Seconds 2
      $health = (& docker inspect --format '{{.State.Health.Status}}' (& docker compose ps -q postgres) 2>$null)
    } while ($health -ne 'healthy' -and (Get-Date) -lt $deadline)
    if ($health -ne 'healthy') { Write-Host 'Postgres did not reach healthy state in time' -ForegroundColor Yellow }

    # Create the pike_test database (idempotent).
    & docker compose exec -T postgres psql -U pikeadmin -d pikedb -c "CREATE DATABASE pike_test;" 2>$null
    Set-Phase 'services' 0
  } finally { Pop-Location }

  Invoke-Migrations 'migrations'
}

function Invoke-Migrations($label) {
  # Bring pike_test to head. Idempotent and quick when it already is — but it
  # usually is not by the time the server phases run: the backend tier drops the
  # public schema on teardown (taking alembic_version with it), so without this
  # the FIRST request-serving process would have to migrate from zero inside its
  # own startup lifespan, which takes minutes and blows the health-check wait.
  Push-Location $BackendDir
  try {
    $env:DATABASE_URL = 'postgresql+asyncpg://pikeadmin:pikepassword@localhost:5432/pike_test'
    & uv run alembic upgrade head
    Set-Phase $label $LASTEXITCODE
  } finally { Pop-Location }
}

function Phase-Backend {
  Write-Header 'backend'
  Ensure-Dir $ResultsDir
  $env:DATABASE_URL = 'postgresql+asyncpg://pikeadmin:pikepassword@localhost:5432/pike_test'
  $env:SECRET_KEY   = 'qa-secret-key-not-for-production'
  $env:SUPER_ADMIN_EMAILS = 'superadmin@test.com'
  $env:AZURE_KEYVAULT_URL = ''
  $env:FRONTEND_URL = 'http://localhost:3000'
  $env:BACKEND_URL  = 'http://localhost:8000'

  $junitOut = Join-Path $ResultsDir 'backend-junit.xml'
  $htmlOut  = Join-Path $ResultsDir 'backend-report.html'
  Push-Location $RepoRoot
  try {
    & uv run --project $BackendDir --with pytest-html python -m pytest qa/automation/backend/modules qa/automation/backend/services `
      --rootdir=qa `
      -c qa/pyproject.toml `
      "--junitxml=$junitOut" `
      "--html=$htmlOut" `
      --self-contained-html `
      --tb=short -v
    Set-Phase 'backend' $LASTEXITCODE
  } finally { Pop-Location }
}

function Stop-Tree($rootPid) {
  # Kill a process and every descendant. Necessary because `uv run uvicorn …`
  # spawns uvicorn as a grandchild — Stop-Process on the `uv` PID leaves the
  # uvicorn process orphaned (Windows has no process-group concept).
  if (-not $rootPid) { return }
  $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$rootPid" -ErrorAction SilentlyContinue
  foreach ($c in $children) { Stop-Tree $c.ProcessId }
  try { Stop-Process -Id $rootPid -Force -ErrorAction SilentlyContinue } catch {}
}

function Start-QaBackend($port, $logPath) {
  # Refuse to start if the port is already in use — better to fail loudly than
  # silently run the suite against a stale leftover server pointing at a
  # drained schema.
  $existing = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
  if ($existing) {
    $owners = ($existing.OwningProcess | Sort-Object -Unique) -join ','
    throw "Port $port already in use (pid $owners). Stop that process before running QA."
  }
  # `qa/qa.env` neutralises the one `backend/.env` entry a Windows shell cannot
  # override — see the comments in that file.
  $envFile = Join-Path $QaRoot 'qa.env'
  # Launch uvicorn directly from the venv (not via `uv run`) so Start-Process
  # tracks the real uvicorn PID — much simpler to stop cleanly.
  $uvicornExe = Join-Path $BackendDir '.venv\Scripts\uvicorn.exe'
  if (-not (Test-Path $uvicornExe)) {
    # Fallback to `uv run` if the venv doesn't have a uvicorn binary on disk.
    return Start-Process -PassThru -WindowStyle Hidden -WorkingDirectory $BackendDir `
      -FilePath 'uv' -ArgumentList 'run','uvicorn','app.main:app','--host','127.0.0.1','--port',$port,'--env-file',$envFile `
      -RedirectStandardOutput $logPath -RedirectStandardError "$logPath.err"
  }
  return Start-Process -PassThru -WindowStyle Hidden -WorkingDirectory $BackendDir `
    -FilePath $uvicornExe -ArgumentList 'app.main:app','--host','127.0.0.1','--port',$port,'--env-file',$envFile `
    -RedirectStandardOutput $logPath -RedirectStandardError "$logPath.err"
}

function Wait-ForHealth($port, $timeoutSec) {
  $deadline = (Get-Date).AddSeconds($timeoutSec)
  do {
    Start-Sleep -Seconds 2
    try { $ok = (Invoke-WebRequest -Uri "http://127.0.0.1:$port/health" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 }
    catch { $ok = $false }
  } while (-not $ok -and (Get-Date) -lt $deadline)
  return $ok
}

function Phase-E2E {
  Write-Header 'e2e'
  Ensure-Dir $ResultsDir

  $env:DATABASE_URL = 'postgresql+asyncpg://pikeadmin:pikepassword@localhost:5432/pike_test'
  $env:SECRET_KEY   = 'qa-e2e-secret-key'
  $env:SUPER_ADMIN_EMAILS = 'superadmin@test.com'
  $env:AZURE_KEYVAULT_URL = ''
  # Set PLAYWRIGHT_PORT when 3000 is taken by something else on the machine.
  # playwright.config.ts starts vite on it with --strictPort and points baseURL
  # at it, so the suite can never silently run against a foreign server on 3000.
  if (-not $env:PLAYWRIGHT_PORT) { $env:PLAYWRIGHT_PORT = '3000' }
  $env:FRONTEND_URL = "http://localhost:$($env:PLAYWRIGHT_PORT)"
  $env:BACKEND_URL  = 'http://localhost:8000'
  $env:PYTHONUNBUFFERED = '1'

  Invoke-Migrations 'e2e-migrations'

  $backendLog = Join-Path $ResultsDir 'e2e-backend.log'
  $backendJob = Start-QaBackend 8000 $backendLog

  if (-not (Wait-ForHealth 8000 180)) {
    Write-Host 'Backend did not become healthy — aborting e2e' -ForegroundColor Yellow
    Stop-Tree $backendJob.Id
    Set-Phase 'e2e' 1
    return
  }

  $E2EDir = Join-Path $QaRoot 'automation\e2e'
  Push-Location $E2EDir
  try {
    $env:CI = 'true'
    $env:VITE_API_BASE_URL = 'http://127.0.0.1:8000/api/v1'
    $env:PLAYWRIGHT_HTML_REPORT = (Join-Path $ResultsDir 'e2e-report')
    $env:PLAYWRIGHT_JSON_REPORT = (Join-Path $ResultsDir 'e2e-results.json')
    # No --reporter here on purpose: the flag replaces the whole list in
    # playwright.config.ts, which would drop the JSON file summarize.py reads.
    & npx playwright test
    Set-Phase 'e2e' $LASTEXITCODE
  } finally { Pop-Location }

  Stop-Tree $backendJob.Id
}

function Phase-Security {
  Write-Header 'security'
  Ensure-Dir $ResultsDir
  $env:DATABASE_URL = 'postgresql+asyncpg://pikeadmin:pikepassword@localhost:5432/pike_test'
  $env:SECRET_KEY   = 'qa-secret-key-not-for-production'
  $env:SUPER_ADMIN_EMAILS = 'superadmin@test.com'
  $env:AZURE_KEYVAULT_URL = ''

  $junitOut = Join-Path $ResultsDir 'security-junit.xml'
  $htmlOut  = Join-Path $ResultsDir 'security-report.html'
  Push-Location $RepoRoot
  try {
    & uv run --project $BackendDir --with pytest-html python -m pytest qa/automation/security `
      --rootdir=qa `
      -c qa/pyproject.toml `
      "--junitxml=$junitOut" `
      "--html=$htmlOut" `
      --self-contained-html `
      --tb=short -v
    Set-Phase 'security' $LASTEXITCODE
  } finally { Pop-Location }
}

function Phase-Performance {
  Write-Header 'performance'
  Ensure-Dir $ResultsDir
  $perfHtml = Join-Path $ResultsDir 'performance-report.html'
  $perfCsv  = Join-Path $ResultsDir 'performance-stats'

  $env:DATABASE_URL = 'postgresql+asyncpg://pikeadmin:pikepassword@localhost:5432/pike_test'
  $env:SECRET_KEY   = 'qa-perf-secret-key'
  $env:SUPER_ADMIN_EMAILS = 'superadmin@test.com'
  $env:AZURE_KEYVAULT_URL = ''
  $env:PYTHONUNBUFFERED = '1'

  Invoke-Migrations 'performance-migrations'

  $perfLog = Join-Path $ResultsDir 'perf-backend.log'
  $backendJob = Start-QaBackend 8000 $perfLog

  if (-not (Wait-ForHealth 8000 180)) {
    Write-Host 'Backend did not become healthy — aborting performance' -ForegroundColor Yellow
    Stop-Tree $backendJob.Id
    Set-Phase 'performance' 1
    return
  }

  Push-Location $RepoRoot
  try {
    & $QaPython -m locust `
      -f qa/automation/performance/locustfile.py `
      --headless -u 10 -r 2 -t 30s `
      --host http://127.0.0.1:8000 `
      --html $perfHtml `
      --csv $perfCsv
    Set-Phase 'performance' $LASTEXITCODE
  } finally { Pop-Location }

  Stop-Tree $backendJob.Id
}

function Phase-Summarize {
  Write-Header 'summarize'
  Ensure-Dir $ResultsDir
  & $QaPython (Join-Path $QaRoot 'scripts\summarize.py') --results $ResultsDir
  Set-Phase 'summarize' $LASTEXITCODE
}

switch ($Phase) {
  'deps'        { Phase-Deps }
  'services'    { Phase-Services }
  'backend'     { Phase-Backend }
  'e2e'         { Phase-E2E }
  'security'    { Phase-Security }
  'performance' { Phase-Performance }
  'summarize'   { Phase-Summarize }
  'all' {
    Phase-Deps
    Phase-Services
    Phase-Backend
    Phase-E2E
    Phase-Security
    Phase-Performance
    Phase-Summarize
  }
}

Write-Header 'phase summary'
$Script:PhaseStatus.GetEnumerator() | ForEach-Object {
  $color = if ($_.Value -eq 0) { 'Green' } else { 'Yellow' }
  Write-Host ("  {0,-18} exit {1}" -f $_.Key, $_.Value) -ForegroundColor $color
}
