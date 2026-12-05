# All arguments are forwarded to uv sync, e.g. --extra win-cuda.
$syncArguments = $args
. (Join-Path $PSScriptRoot 'common.ps1')
Require-WorkbenchUv -Install
& $script:UvBin sync --locked @syncArguments
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $script:UvBin run --no-sync gpr-workbench doctor
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host 'Installed. Start with: powershell -ExecutionPolicy Bypass -File scripts/start.ps1'
