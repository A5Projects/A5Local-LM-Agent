$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$nodeDir = Join-Path $root 'node'
New-Item -ItemType Directory -Force -Path $nodeDir | Out-Null
$download = Join-Path $nodeDir 'node.exe.download'
$expected = '1c331340fa6cac5e4294725959070a143fa0507195a78ad77eed7943f719aac9'
$destination = Join-Path $nodeDir 'node.exe'
if (!(Test-Path -LiteralPath $destination) -or (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLower() -ne $expected) {
    Invoke-WebRequest 'https://nodejs.org/dist/v24.22.2/win-x64/node.exe' -OutFile $download
    if ((Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash.ToLower() -ne $expected) {
        throw 'Node download checksum mismatch. Nothing was installed.'
    }
    Move-Item -LiteralPath $download -Destination $destination -Force
}
Push-Location $root
try {
    npm ci --ignore-scripts --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw 'MXC installation failed.' }
} finally {
    Pop-Location
}
Write-Output 'Sandbox runtime ready. System Node was not changed.'
