# Sets up the Python environment and writes mcp_config.json for this machine.
param(
    [string]$PythonVersion = "3.12"
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv is not installed. Install it from https://docs.astral.sh/uv/ and rerun .\install.ps1."
}

$pluginDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$serverDir = Join-Path $pluginDir "server"

Write-Host "Installing server dependencies with uv (Python $PythonVersion)..."
Push-Location $serverDir
try {
    uv sync --locked --python $PythonVersion
    if ($LASTEXITCODE -ne 0) {
        throw "uv sync failed with exit code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}

$pythonExe = Join-Path $serverDir ".venv\Scripts\python.exe"
$serverScript = Join-Path $serverDir "server.py"
if (-not (Test-Path -LiteralPath $pythonExe)) {
    throw "Expected virtual environment Python at $pythonExe, but it was not found."
}

$mcpConfigPath = Join-Path $pluginDir "mcp_config.json"
$config = [ordered]@{
    mcpServers = [ordered]@{
        "computer-use-win" = [ordered]@{
            command = ($pythonExe -replace "\\", "/")
            args = @(
                "-B",
                ($serverScript -replace "\\", "/")
            )
            env = [ordered]@{
                PYTHONUTF8 = "1"
                PYTHONUNBUFFERED = "1"
                PYTHONIOENCODING = "utf-8"
                PYTHONDONTWRITEBYTECODE = "1"
            }
        }
    }
}

$json = ConvertTo-Json -InputObject $config -Depth 6
[System.IO.File]::WriteAllText($mcpConfigPath, $json + "`n", [System.Text.UTF8Encoding]::new($false))

Write-Host "Wrote $mcpConfigPath"
$expectedDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\computer-use"
if ((Resolve-Path -LiteralPath $pluginDir).Path -ne $expectedDir) {
    Write-Host ""
    Write-Host "Next step: if you want Antigravity to load this plugin globally,"
    Write-Host "copy or clone it to:"
    Write-Host "  $expectedDir"
    Write-Host "and run .\install.ps1 from there (or refresh Plugins / restart Antigravity)."
} else {
    Write-Host "Done. Refresh Plugins or restart Antigravity if it does not appear immediately."
}
