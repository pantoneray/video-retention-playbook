param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$venvPy = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$scriptPath = Join-Path $PSScriptRoot 'scripts\check_env.py'

if (Test-Path -LiteralPath $venvPy) {
    & $venvPy $scriptPath @ExtraArgs
    exit $LASTEXITCODE
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 $scriptPath @ExtraArgs
    exit $LASTEXITCODE
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python $scriptPath @ExtraArgs
    exit $LASTEXITCODE
} else {
    [Console]::Error.WriteLine('ERROR: Python 3.9+ not found.')
    exit 2
}
