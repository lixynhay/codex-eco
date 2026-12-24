param(
    [string]$Python = "python",
    [switch]$Hardware,
    [string]$ReportPath
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if ($ReportPath) { $ReportPath = [IO.Path]::GetFullPath($ReportPath) }
$oldData = $env:ECO_DATA_DIR
$temp = Join-Path ([IO.Path]::GetTempPath()) ("eco-validation-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $temp | Out-Null
Push-Location $root
try {
    $env:ECO_DATA_DIR = $temp
    & $Python -c "import sys; assert sys.version_info >= (3,12), 'Python 3.12+ required'; print(sys.version)"
    if ($LASTEXITCODE -ne 0) { throw "Python check failed" }
    & $Python -m unittest discover -v
    if ($LASTEXITCODE -ne 0) { throw "Unit tests failed" }
    if ($Hardware) {
        $json = & $Python validation_probe.py
        if ($LASTEXITCODE -ne 0) { throw "Hardware validation failed" }
        $json | Write-Output
        if ($ReportPath) { $json | Set-Content -LiteralPath $ReportPath -Encoding utf8 }
    } elseif ($ReportPath) {
        throw "ReportPath requires -Hardware"
    }
} finally {
    $env:ECO_DATA_DIR = $oldData
    Pop-Location
    Remove-Item -LiteralPath $temp -Recurse -Force
}
