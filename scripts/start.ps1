$uiArguments = $args
. (Join-Path $PSScriptRoot 'common.ps1')
Require-WorkbenchUv
if (-not (Test-Path -LiteralPath '.venv' -PathType Container)) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'install.ps1')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
# Do not resync away GPU extras on launch.
& $script:UvBin run --no-sync gpr-ui @uiArguments
exit $LASTEXITCODE
