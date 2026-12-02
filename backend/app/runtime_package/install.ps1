# Pike Runtime installer for Windows (Server 2019+ / Windows 10+).
#
# Served by the Pike backend at /api/v1/runtime/install.ps1 with that backend's
# address filled in. Org admins copy the one-line command from Org -> Runtimes
# ("Install on Windows"); run it once in an elevated PowerShell:
#
#   irm '<backend>/api/v1/runtime/install.ps1' | iex; Install-PikeRuntime -Key 'pk_rt_...'
#
# Upgrade later without the key (it reuses the one saved on the server):
#   irm '<backend>/api/v1/runtime/install.ps1' | iex; Install-PikeRuntime
# Remove:   ... | iex; Uninstall-PikeRuntime            (add -RemoveFiles to delete the folder)
#
# It installs Python 3.12 if needed (winget), downloads the runtime package from
# the backend (always the backend's own version), creates a virtual environment,
# installs the runtime's libraries, writes .env, and registers a "PikeRuntime"
# scheduled task that starts it at boot and keeps it running. Running it again
# upgrades in place. Uninstall-PikeRuntime removes the task.

$script:PikeDefaultApiUrl = '__PIKE_API_URL__'

function Write-PikeStep([string]$Message) {
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Find-PikePython {
    # A Python 3.11+ interpreter: the py launcher first, then PATH, then the
    # default machine-wide install locations.
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in '3.12', '3.13', '3.11') {
            try {
                $exe = (& py "-$v" -c "import sys; print(sys.executable)" 2>$null)
                if ($LASTEXITCODE -eq 0 -and $exe) { $candidates += $exe.Trim() }
            } catch { }
        }
    }
    $onPath = Get-Command python -ErrorAction SilentlyContinue
    if ($onPath) { $candidates += $onPath.Source }
    $candidates += @(
        "$env:ProgramFiles\Python312\python.exe",
        "$env:ProgramFiles\Python313\python.exe",
        "$env:ProgramFiles\Python311\python.exe"
    )
    foreach ($c in $candidates) {
        if (-not $c -or -not (Test-Path $c)) { continue }
        if ($c -like '*WindowsApps*') { continue }  # the Store stub, not a real interpreter
        try {
            $ok = (& $c -c "import sys; print(int(sys.version_info >= (3, 11)))" 2>$null)
            if ($LASTEXITCODE -eq 0 -and "$ok".Trim() -eq '1') { return $c }
        } catch { }
    }
    return $null
}

function Install-PikeRuntime {
    [CmdletBinding()]
    param(
        # Omit to reuse the key already in <InstallDir>\.env (upgrades).
        [string]$Key,
        [string]$ApiUrl = $script:PikeDefaultApiUrl,
        [string]$InstallDir = 'C:\PikeRuntime',
        [string]$TaskName = 'PikeRuntime',
        # The account the runtime runs as. NETWORK SERVICE is low-privilege and
        # reaches network resources (e.g. SQL Server with Windows auth) as the
        # computer account. Use -RunAsSystem only if workflows need more.
        [switch]$RunAsSystem
    )
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'

    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this in an elevated PowerShell (Run as administrator).'
    }
    if (-not $Key) {
        $existing = Join-Path $InstallDir '.env'
        if (Test-Path $existing) {
            $line = Get-Content $existing | Where-Object { $_ -like 'PIKE_RUNTIME_KEY=*' } | Select-Object -First 1
            if ($line) { $Key = $line.Substring('PIKE_RUNTIME_KEY='.Length).Trim() }
        }
        if (-not $Key) { throw "Pass -Key 'pk_rt_...' (copy it from Org -> Runtimes). No existing install with a saved key was found in $InstallDir." }
        Write-PikeStep "Reusing the key saved in $existing"
    }
    if (-not $Key.StartsWith('pk_rt_')) { throw "That isn't a runtime key - it should start with 'pk_rt_'." }
    $ApiUrl = $ApiUrl.TrimEnd('/')
    if ($ApiUrl -notmatch '^https?://' -or $ApiUrl -like '*__PIKE_API_URL__*') {
        throw 'Pass -ApiUrl with the backend address, e.g. https://<backend>/api/v1'
    }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $headers = @{ Authorization = "Bearer $Key" }

    Write-PikeStep "Checking the key with $ApiUrl"
    try {
        Invoke-RestMethod -Method Post -Uri "$ApiUrl/runtime/heartbeat" -Headers $headers -TimeoutSec 30 | Out-Null
    } catch {
        throw "The backend did not accept this key ($($_.Exception.Message)). Check the key and that this server can reach $ApiUrl over HTTPS."
    }

    Write-PikeStep 'Finding Python 3.11+'
    $python = Find-PikePython
    if (-not $python) {
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            throw 'Python 3.12 is not installed and winget is not available. Install Python 3.12 (64-bit, for all users) from https://www.python.org/downloads/windows/ and run this again.'
        }
        Write-PikeStep 'Installing Python 3.12 with winget'
        winget install --exact --id Python.Python.3.12 --scope machine --silent --accept-package-agreements --accept-source-agreements | Out-Host
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
        $python = Find-PikePython
        if (-not $python) { throw 'Python 3.12 was installed but could not be found. Open a new PowerShell and run this again.' }
    }
    Write-Host "    $python"

    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) {
        Write-PikeStep 'Stopping the running runtime (upgrade)'
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'cmd.exe'" |
            Where-Object { $_.CommandLine -and $_.CommandLine -like "*$InstallDir*" } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    }

    Write-PikeStep "Downloading the runtime package into $InstallDir"
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    $zip = Join-Path $env:TEMP 'pike-runtime.zip'
    Invoke-WebRequest -Uri "$ApiUrl/runtime/package.zip" -Headers $headers -OutFile $zip -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath $InstallDir -Force
    Remove-Item $zip -Force

    Write-PikeStep 'Creating the Python environment and installing libraries (a few minutes the first time)'
    $venvPython = Join-Path $InstallDir '.venv\Scripts\python.exe'
    if (-not (Test-Path $venvPython)) { & $python -m venv (Join-Path $InstallDir '.venv') }
    & $venvPython -m pip install --quiet --upgrade pip | Out-Host
    & $venvPython -m pip install --quiet -r (Join-Path $InstallDir 'requirements.txt') | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'Installing the runtime libraries failed - see the pip output above.' }

    Write-PikeStep 'Writing settings (.env)'
    $envFile = Join-Path $InstallDir '.env'
    Set-Content -Path $envFile -Encoding ascii -Value @("PIKE_API_URL=$ApiUrl", "PIKE_RUNTIME_KEY=$Key")
    $account = if ($RunAsSystem) { 'NT AUTHORITY\SYSTEM' } else { 'NT AUTHORITY\NETWORK SERVICE' }
    # The key is in .env: only administrators, SYSTEM and the runtime's account may read it.
    icacls $envFile /inheritance:r /grant:r '*S-1-5-32-544:F' '*S-1-5-18:F' "${account}:R" | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir 'logs') | Out-Null
    icacls $InstallDir /grant "${account}:(OI)(CI)M" /T | Out-Null

    Write-PikeStep "Registering the '$TaskName' task (starts at boot, restarts if it stops)"
    $action = New-ScheduledTaskAction -Execute (Join-Path $InstallDir 'run.cmd') -WorkingDirectory $InstallDir
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
        -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -MultipleInstances IgnoreNew `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $taskPrincipal = New-ScheduledTaskPrincipal -UserId $account -LogonType ServiceAccount -RunLevel Limited
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -Principal $taskPrincipal -Description 'Pike workflow runtime' -Force | Out-Null

    Write-PikeStep 'Starting the runtime'
    $log = Join-Path $InstallDir 'logs\runtime.log'
    $before = if (Test-Path $log) { (Get-Item $log).Length } else { 0 }
    Start-ScheduledTask -TaskName $TaskName
    $deadline = (Get-Date).AddSeconds(90)
    $online = $false
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        if (Test-Path $log) {
            $fs = [IO.File]::Open($log, 'Open', 'Read', 'ReadWrite')
            try {
                $null = $fs.Seek([Math]::Min($before, $fs.Length), 'Begin')
                $tail = (New-Object IO.StreamReader($fs)).ReadToEnd()
            } finally { $fs.Close() }
            if ($tail -match 'heartbeat ok') { $online = $true; break }
            if ($tail -match 'Traceback') { break }
        }
    }
    if ($online) {
        Write-Host ''
        Write-Host "Pike Runtime is running and connected to $ApiUrl." -ForegroundColor Green
        Write-Host "  Folder: $InstallDir    Log: $log    Task: $TaskName (runs as $account)"
        Write-Host '  It now shows Online on the Runtimes page. Run the same command again to upgrade.'
    } else {
        Write-Warning "The runtime did not report in within 90 seconds. Check $log"
        if (Test-Path $log) { Get-Content $log -Tail 30 | Out-Host }
    }
}

function Uninstall-PikeRuntime {
    [CmdletBinding()]
    param(
        [string]$InstallDir = 'C:\PikeRuntime',
        [string]$TaskName = 'PikeRuntime',
        [switch]$RemoveFiles
    )
    $ErrorActionPreference = 'Stop'
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'cmd.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*$InstallDir*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    if ($RemoveFiles -and (Test-Path $InstallDir)) { Remove-Item -Recurse -Force $InstallDir }
    Write-Host "Pike Runtime removed$(if ($RemoveFiles) { ' (files deleted)' } else { " (files kept in $InstallDir)" })." -ForegroundColor Green
}
