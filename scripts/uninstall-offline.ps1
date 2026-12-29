<#
.SYNOPSIS
    Uninstalls @dsh-memgraph/dsh-sidebar-ui from DeepSeek Harness cleanly.
#>
[CmdletBinding()]
param(
    [string]$Profile = "desktop",
    [string]$DshBin = "",
    [switch]$PurgeData
)

$ErrorActionPreference = "Stop"
$BundleRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if (-not $DshBin) {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"),
        "E:\Users\$env:USERNAME\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"
    )
    foreach ($c in $candidates) { if (Test-Path $c) { $DshBin = $c; break } }
    if (-not $DshBin) {
        $cmd = Get-Command dsh.cmd -ErrorAction SilentlyContinue
        if ($cmd) { $DshBin = $cmd.Source }
    }
}

if ($DshBin) {
    Write-Host "Removing @dsh-memgraph/dsh-sidebar-ui from DSH profile '$Profile'..." -ForegroundColor Yellow
    & $DshBin plugin --profile $Profile remove "@dsh-memgraph/dsh-sidebar-ui"
} else {
    Write-Warning "dsh.cmd not found; please run: dsh.cmd plugin --profile $Profile remove @dsh-memgraph/dsh-sidebar-ui"
}

if ($PurgeData) {
    $DataDir = Join-Path $BundleRoot "data"
    if (Test-Path $DataDir) {
        Remove-Item -Recurse -Force $DataDir
        Write-Host "Removed plugin data directory: $DataDir" -ForegroundColor Green
    }
}
Write-Host "Uninstall complete. Restart DeepSeek Harness Desktop." -ForegroundColor Green
