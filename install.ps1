param(
    [switch]$SkipVenv
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$pyCmd = $null
$pyArgs = @()
if (Get-Command py -ErrorAction SilentlyContinue) {
    $pyCmd = 'py'
    $pyArgs = @('-3')
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $pyCmd = 'python'
    $pyArgs = @()
} else {
    [Console]::Error.WriteLine('ERROR: Python 3.9+ not found. Install Python 3.9+ and retry.')
    exit 2
}

& $pyCmd @pyArgs -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"
if ($LASTEXITCODE -ne 0) {
    [Console]::Error.WriteLine('ERROR: Python 3.9+ is required.')
    exit 2
}

$venvPy = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not $SkipVenv) {
    if (-not (Test-Path -LiteralPath $venvPy)) {
        & $pyCmd @pyArgs -m venv (Join-Path $PSScriptRoot '.venv')
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    & $venvPy -m pip install --upgrade pip | Out-Null
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $venvPy -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $venvPy (Join-Path $PSScriptRoot 'scripts\check_env.py')
    exit $LASTEXITCODE
} else {
    & $pyCmd @pyArgs -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $pyCmd @pyArgs (Join-Path $PSScriptRoot 'scripts\check_env.py')
    exit $LASTEXITCODE
}
