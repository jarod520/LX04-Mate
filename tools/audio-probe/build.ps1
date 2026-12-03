param(
    [Parameter(Mandatory)][string]$NdkPath
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot/../..").Path
$ndk = (Resolve-Path -LiteralPath $NdkPath).Path
$clang = Join-Path $ndk 'toolchains/llvm/prebuilt/windows-x86_64/bin/armv7a-linux-androideabi27-clang.cmd'
$speex = Join-Path $root 'upstream/home-mate-gateway-linux/speexdsp'
if (!(Test-Path -LiteralPath $clang)) { throw 'Android NDK API 27 compiler not found' }
if (!(Test-Path -LiteralPath "$speex/src/mdf.c")) { throw 'Run git submodule update --init first' }
$build = Join-Path $root 'build/audio-probe'
New-Item -ItemType Directory -Force $build | Out-Null
$objects = foreach ($name in 'mdf','fftwrap','kiss_fft','kiss_fftr') {
    $object = Join-Path $build "$name.o"
    & $clang -O2 -DFLOATING_POINT -DUSE_KISS_FFT -DEXPORT= "-I$speex/include" "-I$speex/src" -c "$speex/src/$name.c" -o $object
    if ($LASTEXITCODE -ne 0) { throw "Compilation failed for $name" }
    $object
}
$binary = Join-Path $build 'audio-probe'
& $clang -O2 -std=c11 -Wall -Wextra -Werror "-I$speex/include" "$PSScriptRoot/probe.c" @objects -o $binary -laaudio -lm
if ($LASTEXITCODE -ne 0) { throw 'Probe build failed' }
$vpm = Join-Path $build 'vpm-replay-probe'
& $clang -O2 -std=c11 -Wall -Wextra -Werror -DFLOATING_POINT "-I$speex/include" "-I$speex/src" "$PSScriptRoot/vpm-replay-probe.c" "$build/kiss_fft.o" "$build/kiss_fftr.o" -o $vpm -ldl -lm
if ($LASTEXITCODE -ne 0) { throw 'VPM probe build failed' }
Write-Output $binary
