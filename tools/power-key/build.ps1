param([Parameter(Mandatory)][string]$NdkPath)
$ErrorActionPreference = 'Stop'
$ndk = (Resolve-Path -LiteralPath $NdkPath).Path
$clang = Join-Path $ndk 'toolchains/llvm/prebuilt/windows-x86_64/bin/armv7a-linux-androideabi27-clang.cmd'
$build = Join-Path (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path 'build/power-key'
New-Item -ItemType Directory -Force $build | Out-Null
$binary = Join-Path $build 'lx04-power-key'
& $clang -O2 -std=c11 -Wall -Wextra -Werror "$PSScriptRoot/power-key.c" -o $binary
if ($LASTEXITCODE -ne 0) { throw 'LX04 power key build failed' }
Write-Output $binary
