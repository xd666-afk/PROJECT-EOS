$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    $Python = Join-Path $Root ".venv\Scripts\python.exe"
    if (-not (Test-Path $Python)) {
        $Python = "python"
    }

    $running = Get-Process -Name "ProjectEos" -ErrorAction SilentlyContinue
    if ($running) {
        throw "ProjectEos.exe is currently running (PID: $($running.Id -join ', ')). Please close it before rebuilding."
    }

    & $Python -m PyInstaller --noconfirm --clean (Join-Path $Root "packaging\project_eos.spec")
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }

    $ExePath = Join-Path $Root "dist\ProjectEos\ProjectEos.exe"
    if (-not (Test-Path $ExePath)) {
        throw "Build failed: $ExePath not found."
    }

    & $ExePath --headless-smoke | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Smoke test failed for $ExePath with exit code $LASTEXITCODE."
    }

    $ZipPath = Join-Path $Root "dist\ProjectEos-win64.zip"
    if (Test-Path $ZipPath) {
        Remove-Item $ZipPath -Force
    }
    Compress-Archive -Path (Join-Path $Root "dist\ProjectEos\*") -DestinationPath $ZipPath
    Write-Host "Built executable: $ExePath"
    Write-Host "Built archive:    $ZipPath"
} finally {
    Pop-Location
}
