$ErrorActionPreference = 'Stop'
$bundled = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
$pythonPath = $env:XAFS_PYTHON
if (-not $pythonPath -and (Test-Path -LiteralPath $bundled)) { $pythonPath = $bundled }
if (-not $pythonPath) {
    $candidate = Get-Command python -ErrorAction SilentlyContinue
    if ($candidate -and $candidate.Source -notmatch 'WindowsApps') { $pythonPath = $candidate.Source }
}
if (-not $pythonPath) { throw 'Set XAFS_PYTHON to the installed Python executable.' }
& $pythonPath -B (Join-Path $PSScriptRoot 'xafs.py') @args
exit $LASTEXITCODE
