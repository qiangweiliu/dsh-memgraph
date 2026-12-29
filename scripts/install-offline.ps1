<#
.SYNOPSIS
    dsh-memgraph v2 Windows 100% Offline Installer for DeepSeek Harness (dsh)
.DESCRIPTION
    Installs dsh-memgraph completely offline (zero internet access required):
    1. Locates Python 3.10+ (Python 3.14+ recommended for stdlib zstd) & dsh CLI.
    2. Optionally installs the bundled pure-Python wheel offline via pip --no-index --no-deps.
    3. Initializes self-contained plugin config under <BundleRoot>\data\dsh-memgraph.config.json.
    4. Mounts @dsh-memgraph/dsh-sidebar-ui into the target dsh profile via local `link:` (zero npm network access).
    5. Runs initial offline verification (`stats`).
.EXAMPLE
    .\scripts\install-offline.ps1
    .\scripts\install-offline.ps1 -Profile desktop -WatchRoots @("D:\workspace", "C:\Users\Me\Projects")
#>
[CmdletBinding()]
param(
    [string]$Profile = "desktop",
    [string]$PythonPath = "",
    [string]$DshBin = "",
    [string]$DshHome = "",
    [string[]]$WatchRoots = @(),
    [switch]$SkipPipInstall,
    [switch]$SkipInitialSync
)

$ErrorActionPreference = "Stop"

$BundleRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PluginDir = Join-Path $BundleRoot "integrations\dsh-sidebar-ui"
$DataDir = Join-Path $BundleRoot "data"
$ConfigPath = Join-Path $DataDir "dsh-memgraph.config.json"

if (-not $DshHome) {
    if ($env:DSH_HOME) { $DshHome = $env:DSH_HOME }
    else { $DshHome = Join-Path $env:USERPROFILE ".dsh" }
}
$RawSessionsDir = Join-Path $DshHome "sessions"

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host " dsh-memgraph v2 Offline Installer (Windows)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "Bundle Root : $BundleRoot"
Write-Host "DSH Home    : $DshHome"
Write-Host "DSH Profile : $Profile"

# 1. Resolve Python 3.10+ (auto-detecting DeepSeek Harness bundled Python 3.12+ first!)
function Resolve-PythonExe {
    param([string]$Explicit, [string]$DshCmdPath)
    if ($Explicit -and (Test-Path $Explicit)) { return (Resolve-Path $Explicit).Path }
    $candidates = @(
        (Join-Path $BundleRoot "runtime\python\python.exe"),
        (Join-Path $DshHome "dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe")
    )
    if ($DshCmdPath) {
        # dsh.cmd lives in <DSH>\resources\runtime\cli\bin\dsh.cmd -> 3 levels up is <DSH>\resources\runtime
        $rtDir = Split-Path (Split-Path (Split-Path $DshCmdPath -Parent) -Parent) -Parent
        $candidates += (Join-Path $rtDir "primary-runtime\dependencies\python\python.exe")
    }
    $candidates += @(
        (Join-Path $env:LOCALAPPDATA "Programs\DeepSeek Harness\resources\runtime\primary-runtime\dependencies\python\python.exe"),
        "E:\Users\$env:USERNAME\AppData\Local\Programs\DeepSeek Harness\resources\runtime\primary-runtime\dependencies\python\python.exe",
        "D:\Python314\python.exe",
        "C:\Python314\python.exe",
        "C:\Python313\python.exe",
        "C:\Python312\python.exe"
    )
    $localPyDir = Join-Path $env:LOCALAPPDATA "Programs\Python"
    if (Test-Path $localPyDir) {
        Get-ChildItem -Path $localPyDir -Directory -Filter "Python3*" -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending |
            ForEach-Object { $candidates += (Join-Path $_.FullName "python.exe") }
    }
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c) -and ($c -notmatch "\\WindowsApps\\")) { return $c }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and ($cmd.Source -notmatch "\\WindowsApps\\")) { return $cmd.Source }
    throw "Python 3.10+ not found. Please install DeepSeek Harness Desktop or Python 3.10+, or pass -PythonPath."
}

# 2. Resolve dsh.cmd
function Resolve-DshCmd {
    param([string]$Explicit)
    if ($Explicit -and (Test-Path $Explicit)) { return (Resolve-Path $Explicit).Path }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"),
        "E:\Users\$env:USERNAME\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd",
        "D:\Program Files\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd",
        "C:\Program Files\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { return $c }
    }
    $cmd = Get-Command dsh.cmd -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $cmd2 = Get-Command dsh -ErrorAction SilentlyContinue
    if ($cmd2) { return $cmd2.Source }
    return ""
}

$DshExe = Resolve-DshCmd -Explicit $DshBin
$PyExe = Resolve-PythonExe -Explicit $PythonPath -DshCmdPath $DshExe
$PyVer = (& $PyExe -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')")
Write-Host "[1/5] Python found: $PyExe (v$PyVer)" -ForegroundColor Green

# 3. Optional offline wheel install (plugin also sets PYTHONPATH=<BundleRoot>\src as portable fallback)
if (-not $SkipPipInstall) {
    $WheelFile = Get-ChildItem -Path $BundleRoot -Filter "dsh_memgraph-*.whl" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($WheelFile) {
        Write-Host "[2/5] Installing pure-Python wheel offline: $($WheelFile.Name)" -ForegroundColor Yellow
        & $PyExe -m pip install --no-index --no-deps --force-reinstall $WheelFile.FullName | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "pip offline install failed (code $LASTEXITCODE); falling back to portable PYTHONPATH mode."
        } else {
            Write-Host "      Wheel installed cleanly." -ForegroundColor Green
        }
    } else {
        Write-Host "[2/5] No wheel found in bundle root; using portable PYTHONPATH mode." -ForegroundColor Yellow
    }
} else {
    Write-Host "[2/5] Skipped pip install (using portable PYTHONPATH mode)." -ForegroundColor Yellow
}

# 4. Initialize self-contained config (preserving existing config if present)
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
if (-not (Test-Path $ConfigPath)) {
    $ResolvedWatchRoots = @()
    if ($WatchRoots.Count -gt 0) {
        $ResolvedWatchRoots = $WatchRoots
    } else {
        $DefaultWs = Join-Path $env:USERPROFILE "Documents\deepseek-harness\default-workspace"
        if (Test-Path $DefaultWs) { $ResolvedWatchRoots += $DefaultWs }
        $ResolvedWatchRoots += $BundleRoot
    }

    $cfgObj = [ordered]@{
        raw_memory_dir  = $RawSessionsDir
        plugin_data_dir = $DataDir
        db_filename     = "memgraph_v2.sqlite3"
        llm             = [ordered]@{
            enabled         = $false
            api_base        = "https://api.openai.com/v1"
            api_key         = $null
            model           = "gpt-4o-mini"
            timeout_seconds = 60.0
            temperature     = 0.2
        }
        embedding       = [ordered]@{
            enabled         = $false
            local_fallback  = $true
            api_base        = "https://api.openai.com/v1"
            api_key         = $null
            model           = "text-embedding-3-small"
            timeout_seconds = 30.0
        }
        summarization   = [ordered]@{
            export_daily_markdown = $true
            max_events_per_day    = 30
            min_record_chars      = 8
        }
        directory       = [ordered]@{
            watch_roots           = $ResolvedWatchRoots
            respect_gitignore     = $true
            max_depth             = 8
            debounce_ms           = 250
            poll_interval_seconds = 1.0
            prefer_watchdog       = $true
            ingest_git_commits    = $true
        }
        arbitration     = [ordered]@{
            use_llm_for_ambiguous = $false
        }
        daemon          = [ordered]@{
            host = "127.0.0.1"
            port = 18765
        }
    }
    $cfgObj | ConvertTo-Json -Depth 6 | Set-Content -Path $ConfigPath -Encoding UTF8
    Write-Host "[3/5] Created self-contained config: $ConfigPath" -ForegroundColor Green
} else {
    Write-Host "[3/5] Keeping existing config: $ConfigPath" -ForegroundColor Green
}

# 5. Mount DSH plugin offline via local `link:` (zero npm registry calls)
if ($DshExe) {
    $LinkSpec = "link:" + ($PluginDir -replace "\\", "/")
    Write-Host "[4/5] Linking plugin into DSH profile '$Profile': $LinkSpec" -ForegroundColor Yellow
    & $DshExe plugin --profile $Profile remove "@dsh-memgraph/dsh-sidebar-ui" 2>$null | Out-Null
    & $DshExe plugin --profile $Profile add $LinkSpec
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to link plugin into DSH profile '$Profile' (exit code $LASTEXITCODE)."
    }
    Write-Host "      Plugin linked successfully." -ForegroundColor Green
} else {
    Write-Warning "[4/5] dsh.cmd not found automatically. Run manually after locating dsh.cmd:"
    Write-Host ("      dsh.cmd plugin --profile {0} add `"link:{1}`"" -f $Profile, ($PluginDir -replace "\\", "/")) -ForegroundColor Yellow
}

# 6. Verify offline runtime & optional initial sync
$env:PYTHONPATH = (Join-Path $BundleRoot "src") + $(if ($env:PYTHONPATH) { ";$($env:PYTHONPATH)" } else { "" })
if (-not $SkipInitialSync) {
    Write-Host "[5/5] Running initial offline sync & graph check..." -ForegroundColor Yellow
    & $PyExe -m dsh_memgraph --config $ConfigPath sync | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Initial sync failed (exit code $LASTEXITCODE)." }
}
& $PyExe -m dsh_memgraph --config $ConfigPath stats
if ($LASTEXITCODE -ne 0) { throw "Verification stats check failed." }

Write-Host ""
Write-Host "Offline installation complete! Please restart DeepSeek Harness Desktop." -ForegroundColor Green
