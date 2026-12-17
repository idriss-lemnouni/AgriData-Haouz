param(
    [switch]$Demo,
    [int]$Port = 5000,
    [string]$Spatialite
)

$ErrorActionPreference = "Stop"
$Racine = $PSScriptRoot
$Venv = Join-Path $Racine ".venv\Scripts\python.exe"
$Python = if (Test-Path -LiteralPath $Venv) { $Venv } else { (Get-Command python).Source }
if ($Spatialite) { $env:SPATIALITE_DLL = $Spatialite }
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"

Push-Location -LiteralPath (Join-Path $Racine "application")
try {
    if ($Demo) {
        & $Python "demo.py" "--port" $Port
    } else {
        Write-Host "AgriParcelles : http://127.0.0.1:$Port  (arrêt : Ctrl+C)"
        & $Python -m flask --app app run --host 127.0.0.1 --port $Port
    }
} finally {
    Pop-Location
}
