# Start the installed local CLI from any working directory.
$taskPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    Write-Error 'Missing .venv. Run: python -m venv .venv; ./.venv/Scripts/python.exe -m pip install -e .'
    exit 1
}
& $taskPython (Join-Path $PSScriptRoot 'table_ocr.py') @args
exit $LASTEXITCODE
