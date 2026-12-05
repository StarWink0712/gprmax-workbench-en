$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$script:ProjectDir = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $script:ProjectDir

function Find-WorkbenchUv {
    $command = Get-Command uv -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $candidates = @(
        (Join-Path $env:USERPROFILE '.local\bin\uv.exe'),
        (Join-Path $env:USERPROFILE '.cargo\bin\uv.exe')
    )
    if ($env:UV_INSTALL_DIR) {
        $candidates = @((Join-Path $env:UV_INSTALL_DIR 'uv.exe')) + $candidates
    }
    if ($env:XDG_BIN_HOME) {
        $candidates = @((Join-Path $env:XDG_BIN_HOME 'uv.exe')) + $candidates
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    return $null
}

function Require-WorkbenchUv {
    param([switch]$Install)
    $script:UvBin = Find-WorkbenchUv
    if ($script:UvBin) { return }
    if (-not $Install) { throw 'Run scripts/install.ps1 first.' }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $installer = Join-Path ([IO.Path]::GetTempPath()) ("gpr-uv-" + [guid]::NewGuid() + '.ps1')
    try {
        Invoke-WebRequest -UseBasicParsing -Uri 'https://astral.sh/uv/install.ps1' -OutFile $installer
        & powershell -NoProfile -ExecutionPolicy Bypass -File $installer
        if ($LASTEXITCODE -ne 0) { throw 'uv installation failed.' }
    } finally {
        Remove-Item -LiteralPath $installer -ErrorAction SilentlyContinue
    }
    $script:UvBin = Find-WorkbenchUv
    if (-not $script:UvBin) { throw 'Add the uv installation directory to PATH and retry.' }
}
